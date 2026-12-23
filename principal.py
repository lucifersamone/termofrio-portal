import streamlit as st
import pandas as pd
import sqlite3
import requests
import os
from datetime import datetime, date, timedelta
from pandas.tseries.offsets import BusinessDay
import numpy as np
import altair as alt
import base64
import io
import tempfile
import random
import matplotlib.pyplot as plt
import matplotlib.patches as patches
from fpdf import FPDF
import psycopg2
import re
import math
from typing import List, Dict, Any


# 1. Configuración obligatoria de Streamlit
st.set_page_config(
    page_title="Portal Termofrio",
    layout="wide"
)
import math
from typing import List, Dict, Any

import re

def extraer_medidas_cm(texto_spec: str):
    texto = str(texto_spec or "")
    m_a = re.search(r"\bA\s*:\s*(\d+(?:[.,]\d+)?)", texto, re.IGNORECASE)
    m_b = re.search(r"\bB\s*:\s*(\d+(?:[.,]\d+)?)", texto, re.IGNORECASE)
    m_h = re.search(r"\bH\s*:\s*(\d+(?:[.,]\d+)?)", texto, re.IGNORECASE)

    def _f(m):
        return float(m.group(1).replace(",", ".")) if m else 0.0

    # Si no dice A:/B:/H:, toma los primeros números en orden (ancho, alto, largo)
    if not (m_a or m_b or m_h):
        nums = [float(x.replace(",", ".")) for x in re.findall(r"\d+(?:[.,]\d+)?", texto)]
        return (
            nums[0] if len(nums) > 0 else 0.0,
            nums[1] if len(nums) > 1 else 0.0,
            nums[2] if len(nums) > 2 else 0.0,
        )

    return _f(m_a), _f(m_b), _f(m_h)

def calcular_superficie_item_m2(item: Dict[str, Any]) -> float:
    """Calcula superficie exterior aproximada (m²) de una pieza para aislación."""
    tipo = str(item.get('tipo', item.get('Descripción', item.get('descripcion', '')))).upper().strip()
    cant = max(1, int(float(item.get('cantidad', item.get('Cantidad', 1)) or 1)))
    ancho_m = float(item.get('ancho_cm', 0.0) or 0.0) / 100.0
    alto_m = float(item.get('alto_cm', 0.0) or 0.0) / 100.0
    largo_m = float(item.get('largo_cm', 0.0) or 0.0) / 100.0

    perimetro_m = 2.0 * (ancho_m + alto_m)
    area_seccion_m2 = ancho_m * alto_m

    if 'RECT' in tipo:
        area_unit = perimetro_m * max(largo_m, 0.0)
    elif 'TAPA' in tipo:
        area_unit = area_seccion_m2
    elif any(k in tipo for k in ['PANTALON', 'BIFURCACION', 'DERIVACION', 'TE']):
        # Aproximación de desarrollo para bifurcaciones/derivaciones
        desarrollo_m = max(largo_m, max(ancho_m, alto_m) * 1.2 + 0.3)
        area_unit = perimetro_m * desarrollo_m * 1.15
    else:
        # Codos, reducciones, transiciones u otros accesorios
        desarrollo_m = max(largo_m, max(ancho_m, alto_m) + 0.25)
        area_unit = perimetro_m * desarrollo_m

    return round(area_unit * cant, 2)

def calcular_espesor_por_presion(max_mm: float, presion_sel: str) -> float:
    """Devuelve solo el espesor nominal (mm) según Tabla 4P y la presión seleccionada."""
    if "(B1)" in presion_sel:
        if max_mm <= 700: return 0.5
        elif max_mm <= 1500: return 0.6
        elif max_mm <= 2000: return 0.8
        elif max_mm <= 2400: return 1.0
        else: return 1.5
    elif "(B2)" in presion_sel:
        if max_mm <= 300: return 0.5
        elif max_mm <= 900: return 0.6
        elif max_mm <= 1800: return 0.8
        elif max_mm <= 2400: return 1.0
        else: return 1.5
    elif "(B3)" in presion_sel:
        if max_mm <= 300: return 0.5
        elif max_mm <= 700: return 0.6
        elif max_mm <= 1500: return 0.8
        elif max_mm <= 2400: return 1.0
        else: return 1.5
    elif "(M1)" in presion_sel:
        if max_mm <= 300: return 0.5
        elif max_mm <= 450: return 0.6
        elif max_mm <= 1200: return 0.8
        elif max_mm <= 2400: return 1.0
        else: return 1.5
    elif "(M2)" in presion_sel:
        if max_mm <= 450: return 0.6
        elif max_mm <= 750: return 0.8
        elif max_mm <= 1800: return 1.0
        else: return 1.5
    else:  # + 1500 Pa (M3)
        if max_mm <= 650: return 0.8
        elif max_mm <= 1500: return 1.0
        else: return 1.5


def calcular_materiales_montaje(
    items_pedido: List[Dict[str, Any]], 
    l_tramo_recto_cm: float = 120.0,
    espaciado_soporte_m: float = 2.5
) -> Dict[str, Any]:
    total_piezas = 0
    bocas_tdf = 0
    bocas_balleta = 0
    longitud_total_rectos_m = 0.0
    accesorios_pesados = 0
    perimetro_tdf_cm = 0.0
    perimetro_balleta_cm = 0.0
    grapas_totales = 0

    def clips_por_lado(lado_cm: float) -> int:
        if lado_cm <= 40.0: return 1
        elif lado_cm <= 80.0: return 2
        else: return math.ceil(lado_cm / 30.0)

    for item in items_pedido:
        tipo = str(item.get('tipo', '')).upper().strip()
        cant = int(item.get('cantidad', 1))
        ancho = float(item.get('ancho_cm', 0.0))
        alto = float(item.get('alto_cm', 0.0))
        largo = float(item.get('largo_cm', 0.0))
        
        # Detectamos qué tipo de unión eligió el usuario
        u_ent = str(item.get('union_entrada', '')).upper()
        u_sal = str(item.get('union_salida', '')).upper()
        texto_union = f"{u_ent} {u_sal}"
        es_balleta = any(k in texto_union for k in ['BALLETA', 'CORREDERA', 'SLIP']) and ('TDF' not in texto_union and 'TDC' not in texto_union)

        perimetro_boca_cm = 2.0 * (ancho + alto)

        if 'RECT' in tipo:
            tramos = math.ceil(largo / l_tramo_recto_cm) if largo > 0 else 1
            piezas_reales = tramos * cant
            total_piezas += piezas_reales
            longitud_total_rectos_m += (largo / 100.0) * cant
            bocas_item = piezas_reales * 2
        elif any(k in tipo for k in ['PANTALON', 'BIFURCACION', 'DERIVACION', 'TE']):
            piezas_reales = cant
            total_piezas += cant
            accesorios_pesados += cant
            bocas_item = cant * 3
        elif 'TAPA' in tipo:
            piezas_reales = cant
            total_piezas += cant
            bocas_item = cant * 1
        else:
            piezas_reales = cant
            total_piezas += cant
            accesorios_pesados += cant
            bocas_item = cant * 2

        if es_balleta:
            bocas_balleta += bocas_item
            perimetro_balleta_cm += perimetro_boca_cm * piezas_reales
        else:
            bocas_tdf += bocas_item
            perimetro_tdf_cm += perimetro_boca_cm * piezas_reales
            grapas_por_boca = 2 * (clips_por_lado(ancho) + clips_por_lado(alto))
            grapas_totales += grapas_por_boca * (bocas_item // 2)

    # Juntas estimadas por tipo de unión
    juntas_tdf = math.ceil(bocas_tdf / 2) if bocas_tdf > 0 else 0
    juntas_balleta = math.ceil(bocas_balleta / 2) if bocas_balleta > 0 else 0
    juntas_totales = juntas_tdf + juntas_balleta

    materiales = []

    # 1. Insumos exclusivos de TDF (solo aparecen si hay piezas TDF)
    if juntas_tdf > 0:
        perim_prom_tdf_m = (perimetro_tdf_cm / max(1, bocas_tdf / 2)) / 100.0 if perimetro_tdf_cm > 0 else 1.6
        metros_gasket = round(juntas_tdf * perim_prom_tdf_m * 1.10, 1)
        materiales.extend([
            {"item": "Esquineros / Tacos TDF", "cantidad": juntas_tdf * 8, "unidad": "un", "especificacion": "Acero galvanizado estándar T-25b (8 por junta TDF)"},
            {"item": "Pernos Coche 3/8\" x 1\" c/tuerca", "cantidad": juntas_tdf * 4, "unidad": "un", "especificacion": "Grado 2 galvanizado (4 por junta TDF)"},
            {"item": "Grapas / Clips TDF (Cleats)", "cantidad": max(grapas_totales, juntas_tdf * 4), "unidad": "un", "especificacion": "L=150 mm (según perímetro SMACNA)"},
            {"item": "Burlete de Goma", "cantidad": metros_gasket, "unidad": "m", "especificacion": "Espuma celda cerrada / Butilo 3/16\" x 1/2\""}
        ])

    # 2. Insumos exclusivos de Balleta / Corredera (solo aparecen si hay piezas Balleta)
    if juntas_balleta > 0:
        perim_prom_bal_m = (perimetro_balleta_cm / max(1, bocas_balleta / 2)) / 100.0 if perimetro_balleta_cm > 0 else 1.2
        metros_sellado = round(juntas_balleta * perim_prom_bal_m, 1)
        tubos_sellador = max(1, math.ceil(metros_sellado / 15.0)) # ~15 m lineales por cartucho/galón proporcional
        materiales.extend([
            {"item": "Tornillos Autoperforantes #8 x 1/2\"", "cantidad": juntas_balleta * 8, "unidad": "un", "especificacion": "Fijación de correderas/balletas y esquinas (SMACNA)"},
            {"item": "Sellador de Ductos (Mastique / Silicona)", "cantidad": tubos_sellador, "unidad": "un (cartuchos)", "especificacion": f"Sellado transversal uniones Balleta (~{metros_sellado} m lineales)"}
        ])

    # 3. Soportería (común para ambos sistemas)
    tramos_soporte_rectos = math.ceil(longitud_total_rectos_m / espaciado_soporte_m)
    trapecios_totales = max(2, tramos_soporte_rectos + accesorios_pesados)

    materiales.extend([
        {"item": "Tacos de Expansión (Drop-in 3/8\")", "cantidad": trapecios_totales * 2, "unidad": "un", "especificacion": "Fijación a losa de hormigón para trapecio"},
        {"item": "Esparrago 3/8\"", "cantidad": trapecios_totales * 2, "unidad": "un (tiras 1m)", "especificacion": "ASTM A36 galvanizada (2 por soporte trapecio)"},
        {"item": "Tuercas y Golillas 3/8\"", "cantidad": trapecios_totales * 4, "unidad": "juegos", "especificacion": "Nivelación y fijación trapecios"}
    ])

    return {
        "resumen_linea": {
            "total_piezas": total_piezas,
            "juntas_estimadas": juntas_totales,
            "juntas_tdf": juntas_tdf,
            "juntas_balleta": juntas_balleta,
            "trapecios_soporte": trapecios_totales
        },
        "materiales": materiales
    }
# ==========================================================
# 👁️ MODO VISOR GERENCIAL (PANTALLA COMPLETA Y SIN CONTRASEÑA)
# ==========================================================
try:
    if st.query_params.get("modo") == "visor":
        # Entregamos TODAS las llaves maestras para saltar la pantalla de contraseña
        st.session_state["logged_in"] = True
        st.session_state["logueado"] = True
        st.session_state["autenticado"] = True
        st.session_state["rol"] = "Visor"
        st.session_state["usuario"] = "Visor Gerencia"
        st.session_state["nombre_usuario"] = "Visor Gerencia"  # 🔑 LA LLAVE QUE FALTABA
        
        # Escondemos los menús para que no puedan salir de la página principal
        st.markdown("""
            <style>
                [data-testid="stSidebar"] {display: none !important;}
                [data-testid="collapsedControl"] {display: none !important;}
                header {display: none !important;}
                .block-container {padding-top: 2rem !important;}
            </style>
        """, unsafe_allow_html=True)
except Exception:
    pass
# ==========================================================

# =================================================================================
# 🚀 GUARDIÁN ULTRA-BLINDADO: ENTRADA DIRECTA DESDE QR SIN LOGIN
# =================================================================================
if "maquina" in st.query_params:
    # 1. Activamos todas las variables de sesión idénticas a un inicio de sesión exitoso
    st.session_state["rol"] = "operario"
    st.session_state["usuario"] = "Operario Taller"
    st.session_state["autenticado"] = True
    st.session_state["logueado"] = True
    st.session_state["logged_in"] = True  # 🔑 Llave exacta que pide la subpágina
    
    # 2. Capturamos la máquina seleccionada limpia y en mayúsculas
    maquina_detectada = str(st.query_params["maquina"]).strip().upper()
    st.session_state["maquina_seleccionada_qr"] = maquina_detectada
    st.session_state["maquina"] = maquina_detectada
    
    # 3. Forzamos el salto inmediato al checklist de mantención
    try:
        st.switch_page("pages/02_Mantencion.py")
    except Exception:
        st.switch_page("02_Mantencion.py")
    st.stop()
# ====================================================================================

# Inicializar estados de sesión básicos para que no fallen las pestañas
if "rol" not in st.session_state:
    st.session_state.rol = "operario"

# --- ADAPTADOR INVISIBLE PARA SUPABASE (VERSION 2.4 - COMPLETO Y ALINEADO) ---
class SQLiteToPostgresCursor:
    def __init__(self, pg_cursor):
        self.pg_cursor = pg_cursor
        self._lastrowid = None
        
    @property
    def lastrowid(self):
        return self._lastrowid
        
    def execute(self, query, vars=None):
        if vars is not None:
            query = query.replace('?', '%s')
            cleaned_vars = []
            for v in vars:
                if hasattr(v, 'item') and callable(getattr(v, 'item')):
                    cleaned_vars.append(v.item())
                else:
                    cleaned_vars.append(v)
            vars = tuple(cleaned_vars)
            
        query = re.sub(r"(?i)\bas\s+'([^']+)'", r'AS "\1"', query)
        query = query.replace('[', '"').replace(']', '"')
        query = re.sub(r'(?i)\bpedidos\b', 'pedidostf', query)
        
        is_insert = query.strip().upper().startswith("INSERT")
        if is_insert and "RETURNING" not in query.upper():
            query = query.rstrip('; ') + " RETURNING id"
            
        res = self.pg_cursor.execute(query, vars)
        
        if is_insert:
            try:
                row = self.pg_cursor.fetchone()
                if row:
                    self._lastrowid = row[0]
            except Exception:
                self._lastrowid = None
        return res
        
    def executemany(self, query, vars_list=None):
        if vars_list is not None:
            query = query.replace('?', '%s')
            cleaned_vars_list = []
            for vars in vars_list:
                cleaned_vars = []
                for v in vars:
                    if hasattr(v, 'item') and callable(getattr(v, 'item')):
                        cleaned_vars.append(v.item())
                    else:
                        cleaned_vars.append(v)
                cleaned_vars_list.append(tuple(cleaned_vars))
            vars_list = cleaned_vars_list
            
        query = re.sub(r"(?i)\bas\s+'([^']+)'", r'AS "\1"', query)
        query = query.replace('[', '"').replace(']', '"')
        query = re.sub(r'(?i)\bpedidos\b', 'pedidostf', query)
        return self.pg_cursor.executemany(query, vars_list)
        
    def __getattr__(self, name):
        return getattr(self.pg_cursor, name)

class SupabaseSQLAdapter:
    def __init__(self):
        self.conn = psycopg2.connect(
            host=st.secrets["DB_HOST"],
            database=st.secrets["DB_NAME"],
            user=st.secrets["DB_USER"],
            port=st.secrets["DB_PORT"],
            password=st.secrets["DB_PASS"]
        )
        self.conn.autocommit = True
        
    def cursor(self):
        return SQLiteToPostgresCursor(self.conn.cursor())

    def commit(self):
        pass

    def close(self):
        self.conn.close()

    def __getattr__(self, name):
        return getattr(self.conn, name)

# --- LA FUNCIÓN QUE RECONOCERÁ TU CÓDIGO ---
def get_connection(): 
    return SupabaseSQLAdapter()
    
# Configuración extendida de página
st.set_page_config(page_title="Dashboard Fabricacion Ductos", page_icon="termofrio.ico", layout="wide")

# --- RUTAS DE BASES DE DATOS Y RECURSOS ---
BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DB_PROD = os.path.join(BASE_DIR, 'produccion_v55_master.db')
DB_MANT = os.path.join(BASE_DIR, 'mantenimiento_taller.db')
CARPETA_FOTOS = os.path.join(BASE_DIR, "img_maquinas")

# Rutas para el PDF
DIR_RECURSOS = os.path.join(BASE_DIR, 'firma_timbre')
LOGO_PATH = os.path.join(DIR_RECURSOS, 'termofriocopecflux.png')
ISO_PATH = os.path.join(DIR_RECURSOS, 'tfiso.jpg')

# ====================================================================
# FUNCIONES DE UTILIDAD PARA PDF NATIVO
# ====================================================================
def limpiar_texto(text):
    """Limpia caracteres especiales que causan errores en PDFs."""
    if not isinstance(text, str): text = str(text)
    mapping = {"–": "-", "—": "-", "…": "...", "“": '"', "”": '"', "‘": "'", "’": "'"}
    for char, replacement in mapping.items(): text = text.replace(char, replacement)
    return text.encode("latin-1", "replace").decode("latin-1")

# ====================================================================
# FUNCIONES DE BASE DE DATOS
# ====================================================================
def get_connection():
    return SupabaseSQLAdapter() 

def obtener_siguiente_correlativo_obra(obra_codigo, tf):
    conn = get_connection()
    c = conn.cursor()
    obra_segura = obra_codigo if (obra_codigo and str(obra_codigo).strip() != "" and obra_codigo != "Seleccione Obra...") else "NULO_OBRA_XYZ"
    tf_seguro = tf if (tf and str(tf).strip() != "") else "NULO_TF_XYZ"
    
    c.execute("""
        SELECT num_pedido 
        FROM pedidos 
        WHERE obra_codigo = ? OR tf = ?
        ORDER BY id DESC LIMIT 1
    """, (obra_segura, tf_seguro))
    
    resultado = c.fetchone()
    conn.close()

    if resultado and resultado[0]:
        ultimo_num_texto = str(resultado[0])
        try:
            if "-" in ultimo_num_texto:
                ultimo_numero = int(ultimo_num_texto.split('-')[-1])
            else:
                ultimo_numero = int(ultimo_num_texto)
            nuevo_numero = ultimo_numero + 1
        except ValueError: nuevo_numero = 1
    else: nuevo_numero = 1
        
    return f"OT-{nuevo_numero}"

@st.cache_resource
def actualizar_bd_estructuras():
    conn = get_connection(); c = conn.cursor()
    try: c.execute("ALTER TABLE pedidos ADD COLUMN observaciones TEXT DEFAULT ''") 
    except: pass
    try: c.execute("ALTER TABLE pedidos ADD COLUMN estado_despacho TEXT DEFAULT 'En Taller'") 
    except: pass
    try: c.execute("ALTER TABLE pedidos ADD COLUMN fecha_despacho DATE") 
    except: pass
    try: c.execute("ALTER TABLE pedidos ADD COLUMN men TEXT DEFAULT ''") 
    except: pass
    try: c.execute("ALTER TABLE pedidos ADD COLUMN nivel_urgencia TEXT DEFAULT 'Normal'")
    except: pass
    try: c.execute("ALTER TABLE pedidos ADD COLUMN ruta_excel TEXT DEFAULT ''")
    except: pass
    try: c.execute('''CREATE TABLE IF NOT EXISTS usuarios_claves (usuario TEXT PRIMARY KEY, clave TEXT, ultimo_2fa DATE)''')
    except: pass
    try: c.execute("ALTER TABLE usuarios_claves ADD COLUMN ultimo_2fa DATE")
    except: pass
    conn.commit(); conn.close()
    return True

actualizar_bd_estructuras()

# --- DIRECTORIO DE USUARIOS Y ROLES (MULTI-OBRA) ---
USUARIOS = {
    "admin": {"clave": "termofrio", "rol": "administrador", "nombre": "Admin Taller"},
    
    "navile": {
        "clave": "1234", "rol": "cliente", "nombre": "Natanael Avile",
        "correo": "navile@termofrio.cl", 
        "tf": ["13655"], "ceco": ["2-11-063"], "obra": ["TF-13655 SANTIAGO WEST TEMPLE"]
    },
    "falvarez": {
        "clave": "1234", "rol": "cliente", "nombre": "Francisco Alvarez",
        "correo": "falvarez@termofrio.cl", 
        "tf": ["13962"], "ceco": ["2-14-026"], "obra": ["TF-13962 PRICESMART"]
    },
    "ainostroza": {
        "clave": "1234", "rol": "cliente", "nombre": "Alejandro Inostroza",
        "correo": "ainostroza@termofrio.cl", 
        "tf": ["13921"], 
        "ceco": ["2-14-024"],
        "obra": ["TF-13921 HOTEL OLA COSTANERA"]
    },
    "malvina": {
        "clave": "1234", "rol": "cliente", "nombre": "Miguel Alviña",
        "correo": "malvina@termofrio.cl", 
        "tf": ["13784", "13817"], 
        "ceco": ["2-12-023", "2-12-024"],
        "obra": ["TF – 13784 ACHS EDIFICIO B PROVIDENCIA", "TF-13817 ACHS - EDIFICIO K1 PISO 1 - EDIFICIO C"]
    },
    "rinostroza": {
        "clave": "1234", "rol": "cliente", "nombre": "Rolando Inostroza",
        "correo": "rinostroza@termofrio.cl", 
        "tf": ["13921"], 
        "ceco": ["2-14-024"],
        "obra": ["TF-13921 HOTEL OLA COSTANERA"]
    },
    "salvarez": {
        "clave": "1234", "rol": "cliente", "nombre": "Sebastian Alvarez",
                "correo": "salvarez@termofrio.cl", 
                "tf": ["13921"], 
                "ceco": ["2-14-024"],
                "obra": ["TF-13921 HOTEL OLA COSTANERA"]
    },
    "rmunoz": {
            "clave": "1234", "rol": "cliente", "nombre": "Roberto Muñoz",
            "correo": "rmunoz@termofrio.cl", 
            "tf": ["13618"], 
            "ceco": ["2-12-022"],
            "obra": ["TF- 13618 NORMAILIZACION HOSPITAL CURACAUTIN"]
    },
    "naliquintui": {
            "clave": "1234", "rol": "cliente", "nombre": "Nicol Aliquintui",
            "correo": "naliquintui@termofrio.cl",
            "tf": ["CC08"],
            "ceco": ["4-08-002"],
            "obra": ["EXTRAS 4-08-002"]
    },
    "cbustos": {
            "clave": "1234", "rol": "cliente", "nombre": "Cristian Bustos",
            "correo": "cbustos@termofrio.cl",
            "tf": ["CC02"],
            "ceco": ["4-02-002"],
            "obra": ["EXTRAS 4-02-002"]
    },
    "jguzman": {
            "clave": "1234", "rol": "cliente", "nombre": "Joel Guzman",
            "correo": "jguzman@termofrio.cl",
            "tf": ["CC02"],
            "ceco": ["4-02-002"],
            "obra": ["EXTRAS 4-02-002"]
    },
    "jcontreras": {
            "clave": "1234", "rol": "cliente", "nombre": "Jose Contreras",
            "correo": "jcontreras@termofrio.cl",
            "tf": ["13940" , "13932"],
            "ceco": ["2-14-025" , "2-14-027"],
            "obra": ["UMAS PAK-ETAPA 1" , "TF-13932 PAK- MASTERPLAN 1A"]
    },
     "mrubilar":  {
            "clave": "1234", "rol": "cliente", "nombre": "Miguel Rubilar",
            "correo": "mrubilar@termofrio.cl",
            "tf": ["13940"],
            "ceco": ["2-14-025"],
            "obra": ["UMAS PAK-ETAPA 1"]
    },
    #act nombre

    "pramirez": {"clave": "1234", "rol": "cliente", "nombre": "Paulo Ramirez", "correo": "pramirez@termofrio.cl"},
    "jabarca": {"clave": "1234", "rol": "cliente", "nombre": "Juan Pablo Abarca", "correo": "jabarca@termofrio.cl"},
    "jhidalgo": {"clave": "1234", "rol": "cliente", "nombre": "Jose Hidalgo", "correo": "jhidalgo@termofrio.cl"},
    "mcataldo": {"clave": "1234", "rol": "cliente", "nombre": "Marco Cataldo", "correo": "mcataldo@termofrio.cl"},
    "adiaz": {"clave": "1234", "rol": "cliente", "nombre": "Ariel Diaz", "correo": "adiaza@termofrio.cl"},
    "jpadilla": {"clave": "1234", "rol": "cliente", "nombre": "Juan Padilla", "correo": "jpadilla@termofrio.cl"},
}

LISTA_DESCRIPCIONES = [
    "Ducto Recto", "Codo", "Codo Transfor.", "Medio Codo", "Transformación", 
    "S", "S Transformada", "Zapato c/ Templador", "Zapato s/ Templador", 
    "Caja Difusora", "Caja Difusora Esp.", "Cachimba", "Collarín", 
    "Collarín c/ Templador", "Cono", "Cuello Normal", "Cuello Presentación", 
    "Curva con Casquete", "Ducto c/ Aleta", "Ducto c/ Templador", 
    "Ducto Cil. Fe N/1 mm", "Ducto Cil. Fe N/1,5 mm", "Ducto Cil. Fe N/2 mm", 
    "Ducto Cil. Fe N/3 mm", "Ducto Cilíndrico", "Ducto Rec. Fe N/1 mm", 
    "Ducto Rec. Fe N/1,5 mm", "Ducto Rec. Fe N/2 mm", "Ducto Rec. Fe N/3 mm", 
    "Pleno", "Tapa", "Transf. Red - Cuad", "Unión c/ Lona", "Vicera c/ Malla", 
    "Plancha Lisa", "Pieza especial"
]

LISTA_SIMETRIAS = ["Asimétrica", "Inferior Parejo", "Pareja Der. - Inf. Pareja", "Pareja Der. - Simétrica", "Pareja Der. - Sup. Pareja", "Pareja Izq. - Inf. Pareja", "Pareja Izq. - Simétrica", "Pareja Izq. - Sup. Pareja", "Simétrica - Inf. Pareja", "Simétrica - Simétrica", "Simétrica - Sup. Pareja", "Simétrico", "Superior Parejo", "Cuadrado"]
LISTA_UNIONES = ["Balleta", "Copla Rodón", "Embutido", "Escu. - Recar. 25", "Escuadra", "Flange", "Liso", "Malla", "Pestaña 15", "Pestaña 25", "Pestaña 30", "Pestaña 40", "Pestaña 50", "TDF", "Triple 50", "Triple 60", "Tapa ciega", "Tapa c/collarin"]

MAPEO_CAMPOS = {
    "Ducto Recto": ["A", "B", "H", "Entrada", "Salida"],
    "Codo": ["A", "B", "Radio", "Simetria", "Angulo", "Entrada", "Salida"],
    "Codo Transfor.": ["A", "B", "Radio", "Simetria", "C", "D", "Angulo", "Entrada", "Salida"],
    "Medio Codo": ["A", "B", "Radio", "Simetria", "Angulo", "Entrada", "Salida"],
    "Transformación": ["A", "B", "Simetria", "C", "D", "H", "Entrada", "Salida"],
    "S": ["A", "B", "d", "H", "Entrada", "Salida"],
    "S Transformada": ["A", "B", "d", "Simetria", "C", "D", "H", "Entrada", "Salida"],
    "Zapato c/ Templador": ["A", "B", "H", "Entrada", "Salida"],
    "Zapato s/ Templador": ["A", "B", "H", "Entrada", "Salida"],
    "Caja Difusora": ["A", "B", "H", "Dia1", "Entrada", "Salida"],
    "Cachimba": ["A", "B", "Angulo", "Entrada", "Salida"],
    "Caja Difusora Esp.": ["A", "B", "H", "Dia1", "Entrada", "Salida"],
    "Collarín": ["H", "Dia1", "Entrada", "Salida"],
    "Collarín c/ Templador": ["H", "Dia1", "Entrada", "Salida"],
    "Cono": ["H", "Dia1", "Dia2", "Entrada", "Salida"],
    "Cuello Normal": ["A", "B", "H", "Entrada", "Salida"],
    "Cuello Presentación": ["A", "B", "H", "Entrada", "Salida"],
    "Curva con Casquete": ["Dia1", "Angulo", "Casquetes", "Entrada", "Salida"], 
    "Ducto c/ Aleta": ["A", "B", "H", "Entrada", "Salida"],
    "Ducto c/ Templador": ["A", "B", "H", "Entrada", "Salida"],
    "Ducto Cil. Fe N/1 mm": ["H", "Dia1", "Entrada", "Salida"],
    "Ducto Cil. Fe N/1,5 mm": ["H", "Dia1", "Entrada", "Salida"],
    "Ducto Cil. Fe N/2 mm": ["H", "Dia1", "Entrada", "Salida"],
    "Ducto Cil. Fe N/3 mm": ["H", "Dia1", "Entrada", "Salida"],
    "Ducto Cilíndrico": ["H", "Dia1", "Entrada", "Salida"],
    "Ducto Rec. Fe N/1 mm": ["A", "B", "H", "Entrada", "Salida"],
    "Ducto Rec. Fe N/1,5 mm": ["A", "B", "H", "Entrada", "Salida"],
    "Ducto Rec. Fe N/2 mm": ["A", "B", "H", "Entrada", "Salida"],
    "Ducto Rec. Fe N/3 mm": ["A", "B", "H", "Entrada", "Salida"],
    "Pleno": ["A", "B", "C", "D", "H", "Entrada", "Salida"],
    "Tapa": ["A", "B", "Entrada", "Salida"],
    "Transf. Red - Cuad": ["A", "B", "Simetria", "H", "Dia1", "Entrada", "Salida"],
    "Unión c/ Lona": ["A", "B", "H", "Entrada", "Salida"],
    "Vicera c/ Malla": ["A", "B", "Entrada", "Salida"],
    "Plancha Lisa": ["A", "B"], 
    "Lona Cilíndrica": ["H", "Dia1", "Entrada", "Salida"],
    "Pieza especial": ["A", "B", "d", "Simetria", "C", "D", "H", "Dia1", "Dia2", "Angulo", "Casquetes", "Entrada", "Salida"]
}

def enviar_codigo_2fa(codigo):
    api_key = st.secrets["RESEND_API_KEY"]
    url = "https://api.resend.com/emails"
    headers = {"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"}
    data = {
        "from": "Sistema Termofrio <onboarding@resend.dev>",
        "to": ["rockandlu1@gmail.com"], 
        "subject": "🔒 Código de Seguridad 2FA - Termofrio SPA",
        "text": f"Tu código de seguridad de doble factor (2FA) para el usuario ADMIN es:\n\n{codigo}\n\nEste código es válido para este inicio de sesión."
    }
    try:
        response = requests.post(url, headers=headers, json=data)
        if response.status_code == 200: return True
        else: return False
    except: return False

def procesar_login_exitoso(user):
    st.session_state.logged_in = True
    st.session_state.username_actual = user
    st.session_state.rol = USUARIOS[user]["rol"]
    st.session_state.nombre_usuario = USUARIOS[user]["nombre"]
    st.session_state.correo_usuario = USUARIOS[user].get("correo", "")
    
    tf_v = USUARIOS[user].get("tf", [])
    st.session_state.tf_usuario = tf_v if isinstance(tf_v, list) else ([tf_v] if tf_v else [])
    ceco_v = USUARIOS[user].get("ceco", [])
    st.session_state.ceco_usuario = ceco_v if isinstance(ceco_v, list) else ([ceco_v] if ceco_v else [])
    obra_v = USUARIOS[user].get("obra", [])
    st.session_state.obra_usuario = obra_v if isinstance(obra_v, list) else ([obra_v] if obra_v else [])
    
    st.session_state.esperando_2fa = False
    st.rerun()

# --- LOGIN UNIFICADO CON BASE DE DATOS ---
if 'logged_in' not in st.session_state:
    st.session_state.logged_in = False
    st.session_state.rol = None
    st.session_state.nombre_usuario = None
    st.session_state.username_actual = None

parametros_url = st.query_params
if parametros_url.get("rol") == "gerencia":
    st.session_state.logged_in = True
    st.session_state.rol = "gerencia"
    st.session_state.nombre_usuario = "Gerencia General"
    st.session_state.username_actual = "gerencia"

if 'esperando_2fa' not in st.session_state: st.session_state.esperando_2fa = False
if 'codigo_2fa_real' not in st.session_state: st.session_state.codigo_2fa_real = None

if not st.session_state.logged_in:
    st.markdown("<h1 style='text-align: center; color: #1f77b4;'>🔒 Acceso al Sistema Termofrio</h1>", unsafe_allow_html=True)
    st.markdown("<br>", unsafe_allow_html=True)
    c1, c2, c3 = st.columns([1, 1, 1])
    with c2:
        if not st.session_state.esperando_2fa:
            with st.form("login_form"):
                st.markdown("#### Ingreso Seguro")
                user = st.text_input("Usuario")
                pwd = st.text_input("Contraseña", type="password")
                if st.form_submit_button("Ingresar 🚀", use_container_width=True):
                    if user in USUARIOS:
                        conn = get_connection(); c = conn.cursor()
                        try:
                            c.execute("SELECT clave, ultimo_2fa FROM usuarios_claves WHERE usuario=?", (user,))
                            row = c.fetchone()
                        except:
                            c.execute("SELECT clave FROM usuarios_claves WHERE usuario=?", (user,))
                            row = c.fetchone()
                            row = (row[0], None) if row else None
                        conn.close()

                        clave_real = row[0] if row else USUARIOS[user]["clave"]
                        ultimo_2fa = pd.to_datetime(row[1]).date() if (row and len(row)>1 and row[1]) else None

                        if pwd == clave_real:
                            if user == "admin":
                                hoy = datetime.now().date()
                                if ultimo_2fa is None or (hoy - ultimo_2fa).days >= 30:
                                    codigo_gen = str(random.randint(100000, 999999))
                                    st.session_state.codigo_2fa_real = codigo_gen
                                    if enviar_codigo_2fa(codigo_gen):
                                        st.session_state.esperando_2fa = True
                                        st.rerun()
                                    else: st.error("Error al enviar 2FA.")
                                else: procesar_login_exitoso(user)
                            else: procesar_login_exitoso(user)
                        else: st.error("Usuario o contraseña incorrectos")
                    else: st.error("Usuario o contraseña incorrectos")
        else:
            st.warning("🛡️ Se requiere Verificación de Seguridad (cada 30 días).")
            st.info("Hemos enviado un código de 6 dígitos al correo registrado.")
            with st.form("form_2fa"):
                codigo_ingresado = st.text_input("Ingresa el código numérico:")
                col_b1, col_b2 = st.columns(2)
                with col_b1:
                    if st.form_submit_button("Verificar Código ✅", use_container_width=True):
                        if codigo_ingresado == st.session_state.codigo_2fa_real:
                            conn = get_connection(); c = conn.cursor()
                            c.execute("SELECT 1 FROM usuarios_claves WHERE usuario='admin'")
                            if c.fetchone(): c.execute("UPDATE usuarios_claves SET ultimo_2fa=? WHERE usuario='admin'", (datetime.now().date(),))
                            else: c.execute("INSERT INTO usuarios_claves (usuario, clave, ultimo_2fa) VALUES (?, ?, ?)", ("admin", USUARIOS["admin"]["clave"], datetime.now().date()))
                            conn.commit(); conn.close()
                            procesar_login_exitoso("admin")
                        else: st.error("❌ Código incorrecto.")
                with col_b2:
                    if st.form_submit_button("Cancelar", use_container_width=True):
                        st.session_state.esperando_2fa = False
                        st.session_state.codigo_2fa_real = None
                        st.rerun()
    st.stop()

# --- BARRA LATERAL CON OPCIÓN DE CAMBIO DE CLAVE ---
with st.sidebar:
    st.markdown(f"👤 **Usuario:** {st.session_state.get('nombre_usuario', 'Visor Gerencia')}")
    st.markdown(f"🏷️ **Rol:** {str(st.session_state.get('rol', 'Visor')).capitalize()}")
    st.divider()
    
    with st.expander("🔑 Cambiar Contraseña"):
        with st.form("form_cambiar_clave"):
            nueva_clave = st.text_input("Nueva Contraseña", type="password")
            confirmar_clave = st.text_input("Confirmar Contraseña", type="password")
            if st.form_submit_button("Actualizar Clave"):
                if nueva_clave and nueva_clave == confirmar_clave:
                    conn = get_connection(); c = conn.cursor()
                    c.execute("INSERT OR REPLACE INTO usuarios_claves (usuario, clave) VALUES (?, ?)", (st.session_state.username_actual, nueva_clave))
                    conn.commit(); conn.close()
                    st.success("✅ Contraseña actualizada correctamente.")
                else: st.error("❌ Las contraseñas no coinciden o están vacías.")

    st.divider()
    if st.button("🚪 Cerrar Sesión", use_container_width=True):
        st.session_state.logged_in = False
        st.session_state.rol = None
        st.session_state.nombre_usuario = None
        st.session_state.username_actual = None
        st.rerun()

# ====================================================================
# FUNCIONES INTERNAS SECUNDARIAS
# ====================================================================
def get_obras_ceco_df():
    conn = get_connection()
    try: df = pd.read_sql("SELECT * FROM maestro_obras", conn)
    except: df = pd.DataFrame()
    conn.close()
    return df

def buscar_datos_por_tf(tf_pedido):
    if not tf_pedido: return None, None
    conn = get_connection()
    try:
        df_obras = pd.read_sql("SELECT * FROM maestro_obras", conn)
        tf_input_clean = str(tf_pedido).upper().replace("TF", "").replace("-", "").strip()
        for _, row in df_obras.iterrows():
            if tf_input_clean in str(row['tf']).upper(): return row['ceco'], row['nombre']
    except: pass
    finally: conn.close()
    return None, None

def get_precios_df_cliente():
    conn = get_connection()
    try: df = pd.read_sql("SELECT * FROM lista_precios", conn)
    except: df = pd.DataFrame()
    conn.close()
    return df

def get_materiales_disponibles_cliente():
    conn = get_connection()
    try:
        df = pd.read_sql("SELECT DISTINCT material FROM lista_precios WHERE material != 'Pieza Especial'", conn)
        materiales = [str(m).strip() for m in df['material'].dropna().unique().tolist() if str(m).strip()]
    except: materiales = []
    conn.close()
    
    materiales_ordenados = sorted(materiales)
    idx_galv = next((i for i, v in enumerate(materiales_ordenados) if v.lower() == "galvanizado"), -1)
    
    if idx_galv != -1:
        galv_item = materiales_ordenados.pop(idx_galv)
        materiales_ordenados.insert(0, galv_item)
    elif not materiales_ordenados: materiales_ordenados = ["Galvanizado"]
    elif "Galvanizado" not in materiales_ordenados: materiales_ordenados.insert(0, "Galvanizado")
    return materiales_ordenados

def buscar_precio_logica_cliente(desc, cant, peso, df_precios, material_seleccionado):
    desc_p = str(desc).upper().strip()
    if material_seleccionado == "Galvanizado":
        match = df_precios[df_precios['item'].str.upper() == desc_p]
        if match.empty:
            for _, r in df_precios.iterrows():
                m = str(r['item']).upper()
                if r['material'] in ['Galvanizado', 'Pieza Especial']:
                    if m in desc_p and len(m)>3: match = pd.DataFrame([r]); break
                    if desc_p in m and len(desc_p)>3: match = pd.DataFrame([r]); break
        if not match.empty:
            d = match.iloc[0]; p = d['precio']; u = str(d['unidad']).lower().strip()
            if u == 'un': return p, cant * p, 'un', f"Lista: {d['item']} (Pieza Esp.)"
            else: return p, peso * p, 'kg', f"Lista: {d['item']} (Galv)"
        else: return 0, 0, "-", "Manual"
    else:
        filtro = df_precios[(df_precios['material'].str.upper() == material_seleccionado.upper()) & (df_precios['unidad'].str.lower() == 'kg')]
        p_base = filtro['precio'].max() if not filtro.empty else 0
        if p_base > 0: return p_base, peso * p_base, 'kg', f"Base {material_seleccionado}"
        else: return 0, 0, "kg", f"Sin precio base"

def calcular_peso_teorico(desc, l_a, l_b, l_c, l_d, l_h, diam, diam2, esp):
    try:
        a = float(str(l_a).replace(',','.')) / 100 if l_a else 0.0
        b = float(str(l_b).replace(',','.')) / 100 if l_b else 0.0
        c = float(str(l_c).replace(',','.')) / 100 if l_c else 0.0
        d = float(str(l_d).replace(',','.')) / 100 if l_d else 0.0
        h = float(str(l_h).replace(',','.')) / 100 if l_h else 0.0
        d1 = float(str(diam).replace(',','.')) / 100 if diam else 0.0
        d2 = float(str(diam2).replace(',','.')) / 100 if diam2 else 0.0
        espesor = float(esp)
        area = 0.0
        desc_upper = str(desc).upper()

        if "RECTO" in desc_upper or "ALETA" in desc_upper or "TEMPLADOR" in desc_upper: area = 2 * (a + b) * h
        elif "CIL" in desc_upper or "CONO" in desc_upper:
            radio_prom = (d1 + d2) / 2 if d2 > 0 else d1
            area = 3.1416 * radio_prom * h
        elif "PLENO" in desc_upper or "CAJA" in desc_upper:
            profundidad = h if h > 0 else 0.25 
            area = 2 * (a + b) * profundidad + (a * b)
        elif "TRANSF" in desc_upper:
            p1 = 2 * (a + b) if a > 0 else 3.1416 * d1
            p2 = 2 * (c + d) if c > 0 else 3.1416 * d2
            area = ((p1 + p2) / 2) * h
        elif "CODO" in desc_upper:
            radio_medio = (a / 2) + 0.15 
            largo_curva = (3.1416 * radio_medio) / 2 
            area = 2 * (a + b) * largo_curva
        elif "S " in desc_upper or " S " in desc_upper: area = 2 * (a + b) * h * 1.2
        elif "TAPA" in desc_upper or "PLANCHA" in desc_upper: area = a * b
        else:
            if h > 0 and (a > 0 or d1 > 0): area = 2 * (a + b) * h if a > 0 else 3.1416 * d1 * h
            else: area = a * b
        peso_base = area * espesor * 8.0 
        return peso_base * 1.15 
    except: return 0.0

def generar_pdf_cliente(pedido_num, tf, obra, ceco, solicitante, items_df, kg_est, observaciones="", men=""):
    """Generador de PDF para Clientes - 100% Nativo en Python, compatible con la Nube."""
    clean_id = str(pedido_num).replace("/", "-").replace("\\", "-").strip()
    temp_dir = tempfile.gettempdir()
    ruta_pdf = os.path.join(temp_dir, f"Comprobante_{clean_id}.pdf")

    try:
        pdf = FPDF(orientation='L', unit='mm', format='A4')
        pdf.add_page()
        
        if os.path.exists(LOGO_PATH):
            try: pdf.image(LOGO_PATH, x=10, y=8, w=40)
            except: pass
        
        pdf.set_font("Arial", "B", 14)
        pdf.set_text_color(85, 85, 85)
        pdf.cell(0, 15, "COMPROBANTE DE SOLICITUD DE FABRICACION - TERMOFRIO SPA", ln=True, align="C")
        pdf.ln(5)

        pdf.set_text_color(0, 0, 0)
        pdf.set_fill_color(245, 245, 245)
        
        pdf.set_font("Arial", "B", 10)
        pdf.cell(30, 6, "N de Pedido:", border=0, fill=True)
        pdf.set_font("Arial", "", 10)
        pdf.cell(60, 6, limpiar_texto(str(pedido_num)), border=0, fill=True)
        
        pdf.set_font("Arial", "B", 10)
        try: kg_est_formateado = f"{float(kg_est):.1f}"
        except: kg_est_formateado = str(kg_est)
        pdf.cell(0, 6, limpiar_texto(f"KG ESTIMADOS TOTALES: {kg_est_formateado} Kg"), border=0, fill=True, ln=True, align="R")

        pdf.set_font("Arial", "B", 10)
        pdf.cell(30, 6, "Obra Destino:", border=0, fill=True)
        pdf.set_font("Arial", "", 10)
        pdf.cell(60, 6, limpiar_texto(str(obra)), border=0, fill=True)
        pdf.set_font("Arial", "B", 10)
        pdf.cell(0, 6, f"Fecha Emision: {datetime.now().strftime('%d/%m/%Y')}", border=0, fill=True, ln=True, align="R")

        pdf.set_font("Arial", "B", 10)
        pdf.cell(30, 6, "Codigo TF/CC:", border=0, fill=True)
        pdf.set_font("Arial", "", 10)
        pdf.cell(60, 6, limpiar_texto(str(tf)), border=0, fill=True)
        pdf.set_font("Arial", "B", 10)
        pdf.cell(60, 6, limpiar_texto(f"CECO: {ceco}"), border=0, fill=True)
        if men and str(men).strip() and str(men) != "nan":
            pdf.cell(0, 6, limpiar_texto(f"MEN: {men}"), border=0, fill=True, ln=True, align="R")
        else:
            pdf.cell(0, 6, "", border=0, fill=True, ln=True)

        pdf.set_font("Arial", "B", 10)
        pdf.cell(30, 6, "Solicitante:", border=0, fill=True)
        pdf.set_font("Arial", "", 10)
        pdf.cell(0, 6, limpiar_texto(str(solicitante)), border=0, fill=True, ln=True)

        pdf.ln(5)

        pdf.set_font("Arial", "B", 9)
        pdf.set_fill_color(105, 105, 105)
        pdf.set_text_color(255, 255, 255)
        pdf.cell(15, 8, "Item", border=1, align="C", fill=True)
        pdf.cell(65, 8, "Descripcion", border=1, fill=True)
        pdf.cell(140, 8, "Medidas y Especificaciones", border=1, fill=True)
        pdf.cell(15, 8, "Cant.", border=1, align="C", fill=True)
        pdf.cell(20, 8, "Espesor", border=1, align="C", fill=True)
        pdf.cell(20, 8, "Kg Est.", border=1, align="C", fill=True, ln=True)

        pdf.set_text_color(0, 0, 0)
        pdf.set_font("Arial", "", 9)
        for _, row in items_df.iterrows():
            try: kg_str = f"{float(row.get('peso_total', 0)):.2f}"
            except: kg_str = str(row.get('peso_total', '0'))
            
            try: esp_str = f"{float(row.get('espesor', 0)):.1f}"
            except: esp_str = str(row.get('espesor', '0'))

            itm = str(row.get('item_numero', row.get('item_num', '')))
            dsc = str(row.get('descripcion', row.get('Descripción', '')))
            
            # --- CORRECCIÓN AQUÍ: Limpieza total de nulos ---
            val_det = row.get('detalles', row.get('Detalles/Medidas', ''))
            if val_det is None or pd.isna(val_det) or str(val_det).lower() in ['none', 'nan']:
                det = ""
            else:
                det = str(val_det).strip()
            # ------------------------------------------------
            
            cnt = str(row.get('cantidad', row.get('Cantidad', '')))

            pdf.cell(15, 6, limpiar_texto(itm), border=1, align="C")
            pdf.cell(65, 6, limpiar_texto(dsc)[:35], border=1) 
            pdf.cell(140, 6, limpiar_texto(det)[:85], border=1) # Ahora 'det' nunca será "None"
            pdf.cell(15, 6, limpiar_texto(cnt), border=1, align="C")
            pdf.cell(20, 6, limpiar_texto(esp_str), border=1, align="C")
            pdf.cell(20, 6, limpiar_texto(kg_str), border=1, align="C", ln=True)

        if observaciones and str(observaciones).strip() and str(observaciones) != "nan":
            pdf.ln(5)
            pdf.set_font("Arial", "I", 9)
            pdf.multi_cell(0, 6, limpiar_texto(f"Comentarios / Observaciones: {observaciones}"), border=1)

        pdf.output(ruta_pdf)
        return ruta_pdf
    except Exception as e:
        print(f"Error generando PDF Cliente nativo: {e}")
        return None

# ====================================================================
# VISTA EXCLUSIVA PARA CLIENTES / SUPERVISORES
# ====================================================================
if st.session_state.rol == "cliente":
    if 'carrito_cliente' not in st.session_state: st.session_state.carrito_cliente = []

    st.markdown("""<style>[data-testid="stSidebarNav"] {display: none;}</style>""", unsafe_allow_html=True)
    
    st.title(f"👋 Bienvenido, {st.session_state.nombre_usuario}")
    st.markdown("Portal de Solicitudes y Seguimiento de Termofrio SPA.")
    
    tab_mis_pedidos, tab_nuevo_pedido = st.tabs(["📦 Mis Pedidos", "✍️ Nuevo Pedido Manual"])
    
    with tab_mis_pedidos:
        st.subheader("Estado de mis solicitudes")
        try:
            conn = get_connection()
            tf_list = st.session_state.tf_usuario
            obra_list = st.session_state.obra_usuario
            
            query = """
            SELECT id, num_pedido as 'num_pedido', quien_envia as 'Solicitante', obra_codigo as 'Obra', 
            fecha_recepcion as 'Ingreso', fecha_limite as 'Fecha Límite', 
            fecha_termino as 'F. Cierre', fecha_despacho as 'F. Despacho',
            estado as 'Estado', kg_estimados as 'Kg Est.', kg_reales as 'Kg Reales'
            FROM pedidos
            WHERE quien_envia = ?
            """
            params = [st.session_state.nombre_usuario]
            
            if tf_list:
                query += f" OR tf IN ({','.join(['?']*len(tf_list))})"
                params.extend(tf_list)
            if obra_list:
                query += f" OR obra_codigo IN ({','.join(['?']*len(obra_list))})"
                params.extend(obra_list)
                
            query += " ORDER BY id DESC"
            df_mis_pedidos = pd.read_sql(query, conn, params=params)
            
            if not df_mis_pedidos.empty:
                filtro_est = st.radio("Filtro de visualización:", ["Todos", "Pendientes (En Taller)", "Terminados (Historial)"], horizontal=True)
                if filtro_est == "Pendientes (En Taller)":
                    df_vista = df_mis_pedidos[df_mis_pedidos['Estado'] == 'Pendiente']
                elif filtro_est == "Terminados (Historial)":
                    df_vista = df_mis_pedidos[df_mis_pedidos['Estado'] == 'Terminado']
                else:
                    df_vista = df_mis_pedidos
                    
                st.dataframe(df_vista.drop(columns=['id']), use_container_width=True, hide_index=True)
                st.markdown("---")
                st.markdown("#### 🔍 Ver Detalle y Descargar Comprobante")
                col_b1, col_b2 = st.columns([1, 2])
                id_ver = None
                with col_b1:
                    pedido_a_ver = st.selectbox(
                        "Seleccionar Pedido:",
                        df_vista['num_pedido'].astype(str) + " / " + df_vista['Obra'],
                        key="cli_ver_ped"
                    )
                    if pedido_a_ver:
                        id_ver = df_vista[df_vista['num_pedido'].astype(str) + " / " + df_vista['Obra'] == pedido_a_ver].iloc[0]['id']
                
                if pedido_a_ver and id_ver is not None:
                    with col_b2:
                        st.markdown("<br>", unsafe_allow_html=True)
                        df_items_raw = pd.read_sql(f"SELECT * FROM items_pedido WHERE pedido_id={id_ver}", conn)
                        obs_query = pd.read_sql(f"SELECT * FROM pedidos WHERE id={id_ver}", conn)
                        fila_ped = obs_query.iloc[0]
                        
                        obs_val = fila_ped['observaciones'] if 'observaciones' in fila_ped else None
                        obs_txt = str(obs_val).strip() if pd.notnull(obs_val) and str(obs_val) not in ['None', 'nan', ''] else ""
                        
                        men_val = fila_ped['men'] if 'men' in fila_ped else None
                        men_txt = str(men_val).strip() if pd.notnull(men_val) and str(men_val) not in ['None', 'nan', ''] else ""

                        if obs_txt or men_txt:
                            msj = ""
                            if men_txt:
                                msj += f"**👤 MEN:** {men_txt} \n"
                            if obs_txt:
                                msj += f"**📝 Comentarios:** {obs_txt}"
                            st.warning(msj)

                        items_para_calculo = []
                        filas_aisl_ped = []
                        total_m2_ped = 0.0

                        if not df_items_raw.empty:
                            df_items_display = df_items_raw[['item_numero', 'descripcion', 'detalles', 'cantidad', 'espesor', 'peso_total']].rename(columns={
                                'item_numero': 'Ítem', 'descripcion': 'Pieza', 'detalles': 'Especificaciones',
                                'cantidad': 'Cant.', 'espesor': 'Esp. (mm)', 'peso_total': 'Kg Est.'
                            })
                            st.dataframe(df_items_display, use_container_width=True, hide_index=True)

                            for idx, row in enumerate(df_items_raw.to_dict(orient="records"), start=1):
                                pieza = str(row.get("descripcion") or "Pieza").strip()
                                spec = str(row.get("detalles") or "").strip()
                                cant = int(float(row.get("cantidad") or 1))
                                num_item = row.get("item_numero") or idx

                                a_cm = float(row.get("ancho_cm") or 0.0)
                                b_cm = float(row.get("alto_cm") or 0.0)
                                h_cm = float(row.get("largo_cm") or 0.0)
                                if a_cm == 0.0 and b_cm == 0.0 and h_cm == 0.0:
                                    a_cm, b_cm, h_cm = extraer_medidas_cm(spec)

                                item_dict = {
                                    "item_num": num_item,
                                    "tipo": pieza,
                                    "Descripción": pieza,
                                    "Detalles/Medidas": spec,
                                    "ancho_cm": a_cm,
                                    "alto_cm": b_cm,
                                    "largo_cm": h_cm,
                                    "cantidad": cant,
                                    "Cantidad": cant,
                                }
                                items_para_calculo.append(item_dict)

                                m2_item = calcular_superficie_item_m2(item_dict)
                                total_m2_ped += m2_item
                                filas_aisl_ped.append({
                                    "Ítem": num_item,
                                    "Descripción": pieza,
                                    "Medidas": spec,
                                    "Cant.": cant,
                                    "Aislación (m²)": m2_item,
                                })

                            res_mont_ped = calcular_materiales_montaje(items_para_calculo)
                            with st.expander("📦 Materiales de Montaje Estimados (Kit Terreno SMACNA)", expanded=False):
                                res_p = res_mont_ped["resumen_linea"]
                                st.info(
                                    f"**Línea de Montaje:** {res_p['total_piezas']} piezas en total | "
                                    f"{res_p['juntas_estimadas']} juntas TDF de acople | "
                                    f"{res_p['trapecios_soporte']} trapecios de soportería estimados."
                                )
                                st.dataframe(
                                    pd.DataFrame(res_mont_ped["materiales"]),
                                    column_config={
                                        "item": "Material",
                                        "cantidad": st.column_config.NumberColumn("Cantidad", format="%.1f"),
                                        "unidad": "Unidad",
                                        "especificacion": "Especificación Técnica / Norma",
                                    },
                                    use_container_width=True,
                                    hide_index=True,
                                )

                            st.markdown("##### 🧊 Aislación Exterior Estimada por Ítem (m²)")
                            st.dataframe(
                                pd.DataFrame(filas_aisl_ped),
                                column_config={
                                    "Cant.": st.column_config.NumberColumn("Cant.", format="%.0f"),
                                    "Aislación (m²)": st.column_config.NumberColumn("Aislación (m²)", format="%.2f"),
                                },
                                use_container_width=True,
                                hide_index=True,
                            )
                            m2_val = total_m2_ped
                            m2_min_pedir = m2_val * 1.10
                            m2_max_pedir = m2_val * 1.15

                            st.markdown(
                                f"""
                                <div style="
                                    background: linear-gradient(135deg, #eef6ff 0%, #dbeafe 100%);
                                    border: 1px solid #bfdbfe;
                                    border-left: 5px solid #1a4a75;
                                    border-radius: 10px;
                                    padding: 14px 18px;
                                    margin: 10px 0 14px 0;
                                    display: flex;
                                    flex-wrap: wrap;
                                    align-items: center;
                                    justify-content: space-between;
                                    gap: 12px;
                                    box-shadow: 0 2px 6px rgba(26, 74, 117, 0.08);
                                ">
                                    <div>
                                        <div style="font-size: 12px; font-weight: 700; text-transform: uppercase; letter-spacing: 0.5px; color: #1e40af;">
                                            🧊 Total Superficie Exterior para Aislación
                                        </div>
                                        <div style="font-size: 24px; font-weight: 800; color: #0f172a; line-height: 1.2; margin-top: 2px;">
                                            {m2_val:,.2f} m²
                                        </div>
                                    </div>
                                    <div style="
                                        background-color: #1a4a75;
                                        color: #ffffff;
                                        padding: 10px 16px;
                                        border-radius: 8px;
                                        text-align: right;
                                    ">
                                        <div style="font-size: 11px; text-transform: uppercase; letter-spacing: 0.4px; opacity: 0.9;">
                                            Sugerido a pedir (10%–15% traslape/holgura)
                                        </div>
                                        <div style="font-size: 20px; font-weight: 800; margin-top: 2px;">
                                            {m2_min_pedir:,.1f} – {m2_max_pedir:,.1f} m²
                                        </div>
                                    </div>
                                </div>
                                """,
                                unsafe_allow_html=True,
                            )

                        # ⚡ MODO SUPERVISORES: Visor HTML Ultrarrápido
                        import base64
                        import os

                        def get_b64(ruta):
                            if not os.path.exists(ruta):
                                ruta_base = os.path.splitext(ruta)[0]
                                for ext in ['.jpg', '.JPG', '.png', '.PNG', '.jpeg', '.JPEG']:
                                    if os.path.exists(ruta_base + ext):
                                        ruta = ruta_base + ext
                                        break
                            if os.path.exists(ruta):
                                with open(ruta, "rb") as f:
                                    ext = ruta.split('.')[-1].lower()
                                    mime = f"image/{ext}" if ext in ['png', 'jpg', 'jpeg'] else "image/jpeg"
                                    return f"data:{mime};base64,{base64.b64encode(f.read()).decode('utf-8')}"
                            return None

                        src_logo = get_b64("firma_timbre/termofriocopecflux.png")
                        src_iso = get_b64("firma_timbre/tfiso.JPG")

                        html_logo = f'<img src="{src_logo}" style="height: 60px;">' if src_logo else '<h1 style="color:#1a4a75; margin:0;">TERMOFRIO SPA</h1>'
                        html_iso = f'<img src="{src_iso}" style="height: 60px;">' if src_iso else ''

                        filas_html = ""
                        suma_kilos_cliente = 0.0
                        material_cliente = "No especificado"

                        if not df_items_raw.empty:
                            if 'material' in df_items_raw.columns:
                                material_cliente = str(df_items_raw.iloc[0].get('material', 'Galvanizado')).strip()
                                if material_cliente in ['nan', 'None', '']:
                                    material_cliente = 'Galvanizado'

                            for _, row in df_items_raw.iterrows():
                                desc = str(row.get('descripcion', '')).replace('nan', '')
                                det = str(row.get('detalles', '')).replace('nan', '')
                                try:
                                    peso_val = float(row.get('peso_total', 0))
                                except Exception:
                                    peso_val = 0.0
                                suma_kilos_cliente += peso_val

                                filas_html += f"""
                                <tr>
                                    <td style="padding: 8px; border: 1px solid #ddd; text-align: center;">{row.get('item_numero', '')}</td>
                                    <td style="padding: 8px; border: 1px solid #ddd;">{desc}</td>
                                    <td style="padding: 8px; border: 1px solid #ddd; text-align: center;">{row.get('cantidad', '')}</td>
                                    <td style="padding: 8px; border: 1px solid #ddd;">{det}</td>
                                    <td style="padding: 8px; border: 1px solid #ddd; text-align: center;">{peso_val:.2f}</td>
                                </tr>
                                """

                        fuente_cli = str(fila_ped.get('fuente', '')).lower()
                        extras_cli = []
                        if "aislación" in fuente_cli or "aislacion" in fuente_cli:
                            extras_cli.append("Aislación Interior")
                        if "forro" in fuente_cli:
                            extras_cli.append("Forro Metálico")
                        str_extras_cli = " | ".join(extras_cli) if extras_cli else "Ninguno"

                        obs_cli = str(fila_ped.get('observaciones', '')).strip()
                        if obs_cli in ['nan', 'None', '']:
                            obs_cli = "Sin observaciones adicionales."

                        men_cli = str(fila_ped.get('men', '')).strip()
                        if men_cli in ['nan', 'None', '']:
                            men_cli = "No especificado"

                        num_ped_limpio = str(fila_ped['num_pedido']).strip().upper().replace("OT-", "").replace("OT", "")
                        obra_limpia = str(fila_ped['obra_codigo']).replace('/', '-').replace('\\', '-')
                        titulo_pdf = f"Comprobante OT-{num_ped_limpio} {obra_limpia}"

                        html_cliente = f"""
                        <!DOCTYPE html>
                        <html>
                        <head>
                            <meta charset="UTF-8">
                            <title>{titulo_pdf}</title>
                            <style>
                                body {{ font-family: Arial, sans-serif; padding: 20px; max-width: 900px; margin: auto; }}
                                @media print {{
                                    .no-imprimir {{ display: none !important; }}
                                    @page {{ margin: 0.5cm; }}
                                }}
                                .btn-magico {{ background-color: #1a4a75; color: white; padding: 15px 30px; border: none; border-radius: 8px; font-size: 18px; cursor: pointer; transition: 0.3s; box-shadow: 0 4px 6px rgba(0,0,0,0.1); }}
                                .btn-magico:hover {{ background-color: #123555; }}
                                table {{ width: 100%; border-collapse: collapse; margin-top: 20px; font-size: 14px; }}
                                th {{ background-color: #1a4a75; color: white; padding: 10px; border: 1px solid #ddd; }}
                                .header-container {{ display: flex; justify-content: space-between; align-items: center; margin-bottom: 20px; }}
                                .header-center {{ flex: 2; text-align: center; }}
                                .header-side {{ flex: 1; }}
                                .header-right {{ text-align: right; }}
                            </style>
                        </head>
                        <body>
                            <div class="no-imprimir" style="text-align: center; margin-bottom: 30px; background-color: #f0f2f6; padding: 20px; border-radius: 10px;">
                                <h3 style="margin-top:0; color:#333;">📄 Visor de Solicitud de Pedido</h3>
                                <p style="color:#666;">Haz clic abajo para guardar tu respaldo definitivo.</p>
                                <button class="btn-magico" onclick="window.print()">🖨️ Guardar como PDF / Imprimir</button>
                            </div>

                            <div id="documento-oficial">
                                <div class="header-container">
                                    <div class="header-side">{html_logo}</div>
                                    <div class="header-center">
                                        <h3 style="color: #555; margin: 0;">Comprobante de Solicitud de Pedido</h3>
                                        <p style="margin: 5px 0 0 0; color: #777;">Copia Supervisor / Cliente</p>
                                    </div>
                                    <div class="header-side header-right">{html_iso}</div>
                                </div>
                                
                                <hr style="border: 1px solid #ccc; margin: 20px 0;">

                                <table style="width: 100%; margin-bottom: 20px; font-size: 16px; border:none;">
                                    <tr>
                                        <td style="border:none;"><strong>Pedido N°:</strong> {fila_ped['num_pedido']}</td>
                                        <td style="border:none; text-align: right; color: #1a4a75;"><strong>Kg Estimados Totales:</strong> {suma_kilos_cliente:.2f} Kg</td>
                                    </tr>
                                    <tr>
                                        <td style="border:none; padding-top: 10px;"><strong>Obra:</strong> {fila_ped['obra_codigo']}</td>
                                        <td style="border:none; padding-top: 10px; text-align: right;"><strong>Solicitante:</strong> {fila_ped.get('quien_envia', 'N/A')}</td>
                                    </tr>
                                    <tr>
                                        <td colspan="2" style="border:none; padding-top: 8px;">
                                            <strong>MEN:</strong> {men_cli}
                                        </td>
                                    </tr>
                                    <tr>
                                        <td colspan="2" style="border:none; padding-top: 15px; border-top: 1px dashed #ccc; margin-top: 15px;">
                                            <strong>Material Principal:</strong> {material_cliente} &nbsp;&nbsp;|&nbsp;&nbsp; <strong>Condición Extra:</strong> <span style="color:#e74c3c; font-weight:bold;">{str_extras_cli}</span>
                                        </td>
                                    </tr>
                                    <tr>
                                        <td colspan="2" style="border:none; padding-top: 10px;">
                                            <strong>Comentarios del Pedido:</strong> {obs_cli}
                                        </td>
                                    </tr>
                                </table>
                                
                                <table>
                                    <thead>
                                        <tr>
                                            <th>Ítem</th>
                                            <th>Descripción</th>
                                            <th>Cant.</th>
                                            <th>Dimensiones / Detalles</th>
                                            <th>Peso (Kg)</th>
                                        </tr>
                                    </thead>
                                    <tbody>
                                        {filas_html}
                                    </tbody>
                                </table>
                                <br><br>
                                <div style="text-align: center; margin-top: 50px;">
                                    <p>_____________________________________</p>
                                    <p style="color: #555; font-weight: bold;">Firma Solicitante / V°B°</p>
                                </div>
                            </div>
                        </body>
                        </html>
                        """

                        st.download_button(
                            label="⬇️ Descargar Visor del Comprobante",
                            data=html_cliente,
                            file_name=f"{titulo_pdf}.html",
                            mime="text/html",
                            type="primary",
                            use_container_width=True
                        )
                        st.caption("💡 Haz clic para descargar el archivo. Luego ábrelo y presiona el botón azul para guardarlo como PDF.")
                
                df_pendientes = df_mis_pedidos[df_mis_pedidos['Estado'] == 'Pendiente'].copy()
                if not df_pendientes.empty:
                    st.divider()
                    st.markdown("#### 🗑️ Anular Pedido")
                    col_del1, col_del2 = st.columns([3, 1])
                    with col_del1:
                        df_pendientes['display_name'] = "Pedido Nº " + df_pendientes['num_pedido'].astype(str) + " / Obra: " + df_pendientes['Obra'].astype(str)
                        pedido_a_borrar = st.selectbox("Selecciona el pedido a anular:", df_pendientes['display_name'])
                    with col_del2:
                        st.markdown("<br>", unsafe_allow_html=True)
                        if st.button("🚫 Anular Seleccionado", type="primary"):
                            id_borrar = df_pendientes[df_pendientes['display_name'] == pedido_a_borrar].iloc[0]['id']
                            cursor = conn.cursor()
                            cursor.execute("DELETE FROM items_pedido WHERE pedido_id = ?", (int(id_borrar),))
                            cursor.execute("DELETE FROM pedidos WHERE id = ?", (int(id_borrar),))
                            conn.commit()
                            st.success("¡Pedido anulado con éxito!")
                            st.rerun()
            else:
                st.info("Aún no tienes pedidos registrados.")
            conn.close()
        except Exception as e:
            st.error(f"Error: {e}")
            
    with tab_nuevo_pedido:
        st.header("Ingresar Requerimientos")
        st.info("Formulario Dinámico: Selecciona la pieza y solo te pediremos las medidas necesarias para su fabricación.")
        
        df_obras_m = get_obras_ceco_df()
        lista_obras = ["Seleccione Obra..."] + df_obras_m['nombre'].tolist() if not df_obras_m.empty else ["Seleccione Obra..."]

        col_m1, col_m2 = st.columns(2)
        tfs_asignados = st.session_state.tf_usuario
        obras_asignadas = st.session_state.obra_usuario
        cecos_asignados = st.session_state.ceco_usuario

        with col_m1:
            if len(tfs_asignados) > 1:
                # VARIAS obras fijas
                obra_manual = st.selectbox("Obra Destino", obras_asignadas)
                idx = obras_asignadas.index(obra_manual)
                tf_manual = st.text_input("Código TF ó CC", value=tfs_asignados[idx], disabled=True)
                ceco_auto = cecos_asignados[idx]
            elif len(tfs_asignados) == 1:
                # 1 SOLA obra fija (Caso Nicol)
                tf_manual = st.text_input("Código TF ó CC", value=tfs_asignados[0], disabled=True)
                obra_manual = st.text_input("Obra Destino", value=obras_asignadas[0], disabled=True)
                ceco_auto = cecos_asignados[0]
            else:
                # MODO EXPERTO (Cualquier obra)
                tf_manual = st.text_input("Código TF ó CC (Ej: 13655 o CC02)", key="tf_m_cli")
                ceco_auto, obra_auto = buscar_datos_por_tf(tf_manual)
                index_obra = 0
                if obra_auto and obra_auto in lista_obras: index_obra = lista_obras.index(obra_auto)
                obra_manual = st.selectbox("Obra Destino", lista_obras + ["Otra (Escribir manual)"], index=index_obra)
                if obra_manual == "Otra (Escribir manual)": 
                    obra_manual = st.text_input("Escribir nombre de la obra:", value=obra_auto if obra_auto else "")

        with col_m2:
            if len(tfs_asignados) >= 1: 
                ceco_manual = st.text_input("CECO", value=ceco_auto, disabled=True)
            else:
                default_ceco = ceco_auto if ceco_auto else ""
                if tf_manual.strip().upper() == "CC02": default_ceco = "4-02-002 EXTRAS"
                ceco_manual = st.text_input("CECO", value=default_ceco)
            
            # EL KEY AQUÍ EVITA EL ERROR ROJO
            men_manual = st.text_input("MEN (Opcional)", key="men_unico")
            
        col_mat, col_aisl = st.columns([2, 1])
        with col_mat: mat_manual = st.selectbox("🛠️ Material General", get_materiales_disponibles_cliente(), key="mat_manual_cliente")
        with col_aisl:
            st.markdown("<br>", unsafe_allow_html=True) 
            aislacion_manual = st.checkbox("🧊 Incluir Aislación Interior", key="chk_aisl_admin")
            forro_metalico_manual = st.checkbox("🛡️ Incluir Forro Metálico", key="chk_forro_admin")
        OPCIONES_PRESION = [
            "± 125 Pa (B1)", "± 250 Pa (B2)", "± 500 Pa (B3)",
            "± 750 Pa (M1)", "+ 1000 Pa (M2)", "+ 1500 Pa (M3)"
        ]
        presion_sel = st.radio(
            "💨 Presión de Trabajo del Equipo (define el espesor de plancha):",
            OPCIONES_PRESION,
            index=0,
            horizontal=True,
            key="pres_radio_cli"
        )

        st.divider()
        st.markdown("#### 🛒 1. Agregar Piezas al Pedido")
        
        df_precios_m = get_precios_df_cliente()
        
        c_p1, c_p2 = st.columns([3, 1])
        with c_p1:
            opcion_desc = st.selectbox("Nombre de la Pieza", ["Seleccione..."] + LISTA_DESCRIPCIONES + ["Otra (Escribir manual)"], key="op_d_cli")
            desc_m = st.text_input("Escribir nombre de la pieza:") if opcion_desc == "Otra (Escribir manual)" else (opcion_desc if opcion_desc != "Seleccione..." else "")
        cant_m = c_p2.number_input("Cantidad", min_value=1, value=1, key="cant_m_cli")

        l_a = l_b = l_c = l_d = l_d_desv = l_h = diam = diam2 = ang = casq = sim = u_ent = u_sal = radio = ""
        
        if desc_m:
            req_fields = MAPEO_CAMPOS.get(desc_m, MAPEO_CAMPOS["Pieza especial"])
            
            with st.expander("📐 Dimensiones de Fabricación", expanded=True):
                col_inputs, col_img = st.columns([3, 2]) 
                
                with col_inputs:
                    if any(k in req_fields for k in ["A", "B", "C", "D", "d"]):
                        cg1 = st.columns(5)
                        if "A" in req_fields: l_a = cg1[0].text_input("Lado A (cm) *", placeholder="Ej: 50", key="a_cli")
                        if "B" in req_fields: l_b = cg1[1].text_input("Lado B (cm) *", placeholder="Ej: 30", key="b_cli")
                        lbl_c = "Lado C (cm)" if desc_m == "Pleno" else "Lado C (cm) *"
                        if "C" in req_fields: l_c = cg1[2].text_input(lbl_c, placeholder="Ej: 20", key="c_cli")
                        lbl_d = "Lado D (cm)" if desc_m == "Pleno" else "Lado D (cm) *"
                        if "D" in req_fields: l_d = cg1[3].text_input(lbl_d, placeholder="Ej: 20", key="d_cli")
                        if "d" in req_fields: l_d_desv = cg1[4].text_input("Desv. d (cm) *", placeholder="Ej: 10", key="desv_cli")
                    
                    if any(k in req_fields for k in ["H", "Dia1", "Dia2", "Angulo", "Radio", "Casquetes"]):
                        cg2 = st.columns(6)
                        if "H" in req_fields: l_h = cg2[0].text_input("Largo H (cm) *", placeholder="Ej: 150", key="h_cli")
                        lbl_dia1 = "Diámetro 1" if desc_m in ["Caja Difusora", "Caja Difusora Esp."] else "Diámetro 1 *"
                        if "Dia1" in req_fields: diam = cg2[1].text_input(lbl_dia1, placeholder="Ej: 25", key="di1_cli")
                        if "Dia2" in req_fields: diam2 = cg2[2].text_input("Diámetro 2 *", placeholder="Ej: 15", key="di2_cli")
                        if "Angulo" in req_fields: ang = cg2[3].text_input("Ángulo (°)", placeholder="Ej: 45", key="an_cli")
                        if "Radio" in req_fields: radio = cg2[4].text_input("Radio (cm) *", placeholder="Ej: 15", key="rad_cli")
                        if "Casquetes" in req_fields: casq = cg2[5].text_input("N° Casq", placeholder="Ej: 3", key="ca_cli")
                    
                    if any(k in req_fields for k in ["Simetria", "Entrada", "Salida"]):
                        cg3 = st.columns(3)
                        if "Simetria" in req_fields: sim = cg3[0].selectbox("Simetría *", [""] + LISTA_SIMETRIAS, key="si_cli")
                        if "Entrada" in req_fields: u_ent = cg3[1].selectbox("Unión Entrada *", [""] + LISTA_UNIONES, key="ue_cli")
                        if "Salida" in req_fields: u_sal = cg3[2].selectbox("Unión Salida *", [""] + LISTA_UNIONES, key="us_cli")

                with col_img:
                    st.markdown("<div style='text-align: center; color: #7f8c8d; font-size: 14px;'><b>Planos de Fabricación</b></div>", unsafe_allow_html=True)
                    try:
                        if desc_m == "Ducto Recto" and l_a and l_b and l_h:
                            a_val = float(str(l_a).replace(',', '.'))
                            b_val = float(str(l_b).replace(',', '.'))
                            h_val = float(str(l_h).replace(',', '.'))
                            if a_val > 0 and b_val > 0 and h_val > 0:
                                fig, (ax1, ax2) = plt.subplots(1, 2, figsize=(6, 3))
                                fig.patch.set_alpha(0.0)
                                ax1.patch.set_alpha(0.0)
                                rect1 = patches.Rectangle((-a_val/2, -b_val/2), a_val, b_val, linewidth=2, edgecolor='#2980b9', facecolor='#d4e6f1')
                                ax1.add_patch(rect1)
                                m1 = max(a_val, b_val)
                                ax1.set_xlim(-m1/2 - m1*0.2, m1/2 + m1*0.2)
                                ax1.set_ylim(-m1/2 - m1*0.2, m1/2 + m1*0.2)
                                ax1.set_aspect('equal'); ax1.axis('off')
                                ax1.text(0, -b_val/2 - m1*0.1, f"A: {a_val}", ha='center', fontsize=10, fontweight='bold')
                                ax1.text(-a_val/2 - m1*0.1, 0, f"B: {b_val}", va='center', rotation=90, fontsize=10, fontweight='bold')
                                ax1.set_title("Corte (A x B)", fontsize=11, color="#34495e", fontweight='bold')
                                
                                ax2.patch.set_alpha(0.0)
                                rect2 = patches.Rectangle((-a_val/2, 0), a_val, h_val, linewidth=2, edgecolor='#27ae60', facecolor='#d5f5e3')
                                ax2.add_patch(rect2)
                                m2 = max(a_val, h_val)
                                ax2.set_xlim(-m2/2 - m2*0.2, m2/2 + m2*0.2)
                                ax2.set_ylim(-h_val*0.1, h_val + h_val*0.1)
                                ax2.set_aspect('equal'); ax2.axis('off')
                                ax2.text(0, -h_val*0.08, f"A: {a_val}", ha='center', fontsize=10, fontweight='bold')
                                ax2.text(a_val/2 + m2*0.08, h_val/2, f"H: {h_val} cm", va='center', fontsize=10, fontweight='bold', color='#c0392b')
                                ax2.set_title("Planta (Largo H)", fontsize=11, color="#34495e", fontweight='bold')
                                st.pyplot(fig)
                                
                        elif desc_m in ["Codo", "Medio Codo"] and l_a and ang and radio:
                            a_val = float(str(l_a).replace(',', '.'))
                            ang_val = float(str(ang).replace(',', '.'))
                            r_in = float(str(radio).replace(',', '.')) 
                            if a_val > 0 and ang_val > 0 and r_in > 0:
                                fig, ax = plt.subplots(figsize=(4, 4))
                                fig.patch.set_alpha(0.0); ax.patch.set_alpha(0.0)
                                r_out = r_in + a_val
                                codo_patch = patches.Wedge((0,0), r_out, 0, ang_val, width=a_val, linewidth=2, edgecolor='#e67e22', facecolor='#fdebd0')
                                ax.add_patch(codo_patch)
                                ax.set_xlim(-r_out*0.2, r_out*1.2)
                                ax.set_ylim(-r_out*0.2, r_out*1.2)
                                ax.set_aspect('equal'); ax.axis('off')
                                ax.text(r_in + a_val/2, -r_out*0.05, f"A: {a_val} cm", ha='center', va='top', fontsize=10, fontweight='bold')
                                ax.text(0, 0, f"{ang_val}°", ha='right', va='top', fontsize=12, fontweight='bold', color='#c0392b')
                                ax.plot([0, r_in], [0, 0], color='black', linestyle='--', linewidth=1)
                                ax.text(r_in/2, r_out*0.05, f"R: {r_in}cm", ha='center', fontsize=9)
                                ax.set_title("Planta de Curvatura", fontsize=11, color="#34495e", fontweight='bold')
                                st.pyplot(fig)

                        elif desc_m == "Transformación" and l_a and l_b and l_c and l_d and l_h:
                            a_val = float(str(l_a).replace(',', '.'))
                            b_val = float(str(l_b).replace(',', '.'))
                            c_val = float(str(l_c).replace(',', '.'))
                            d_val = float(str(l_d).replace(',', '.'))
                            h_val = float(str(l_h).replace(',', '.'))
                            
                            if all(v > 0 for v in [a_val, b_val, c_val, d_val, h_val]):
                                fig, (ax1, ax2) = plt.subplots(1, 2, figsize=(6, 3))
                                fig.patch.set_alpha(0.0)
                                
                                ax1.patch.set_alpha(0.0)
                                rect_ab = patches.Rectangle((-a_val/2, -b_val/2), a_val, b_val, linewidth=2, edgecolor='#2980b9', facecolor='#d4e6f1', alpha=0.5)
                                rect_cd = patches.Rectangle((-c_val/2, -d_val/2), c_val, d_val, linewidth=2, edgecolor='#e67e22', facecolor='#fdebd0', alpha=0.6)
                                ax1.add_patch(rect_ab)
                                ax1.add_patch(rect_cd)
                                m1 = max(a_val, b_val, c_val, d_val)
                                ax1.set_xlim(-m1/2 - m1*0.2, m1/2 + m1*0.2)
                                ax1.set_ylim(-m1/2 - m1*0.2, m1/2 + m1*0.2)
                                ax1.set_aspect('equal'); ax1.axis('off')
                                ax1.text(0, -b_val/2 - m1*0.05, f"Boca 1 (A x B)", ha='center', fontsize=9, color='#2980b9', fontweight='bold')
                                ax1.text(0, d_val/2 + m1*0.05, f"Boca 2 (C x D)", ha='center', fontsize=9, color='#d35400', fontweight='bold')
                                ax1.set_title("Cortes Superpuestos", fontsize=11, color="#34495e", fontweight='bold')
                                
                                ax2.patch.set_alpha(0.0)
                                trap = patches.Polygon([(-a_val/2, 0), (a_val/2, 0), (c_val/2, h_val), (-c_val/2, h_val)], closed=True, linewidth=2, edgecolor='#27ae60', facecolor='#d5f5e3')
                                ax2.add_patch(trap)
                                m2 = max(a_val, c_val, h_val)
                                ax2.set_xlim(-m2/2 - m2*0.2, m2/2 + m2*0.2)
                                ax2.set_ylim(-h_val*0.1, h_val + h_val*0.1)
                                ax2.set_aspect('equal'); ax2.axis('off')
                                ax2.text(0, -h_val*0.08, f"A: {a_val}", ha='center', fontsize=10, fontweight='bold')
                                ax2.text(0, h_val + h_val*0.02, f"C: {c_val}", ha='center', fontsize=10, fontweight='bold')
                                ax2.text(max(a_val, c_val)/2 + m2*0.08, h_val/2, f"H: {h_val} cm", va='center', fontsize=10, fontweight='bold', color='#c0392b')
                                ax2.set_title("Planta (A -> C)", fontsize=11, color="#34495e", fontweight='bold')
                                
                                st.pyplot(fig)

                        elif "A" in req_fields and "B" in req_fields and l_a and l_b:
                            a_val = float(str(l_a).replace(',', '.'))
                            b_val = float(str(l_b).replace(',', '.'))
                            if a_val > 0 and b_val > 0:
                                fig, ax = plt.subplots(figsize=(3, 3))
                                fig.patch.set_alpha(0.0); ax.patch.set_alpha(0.0)
                                rect = patches.Rectangle((-a_val/2, -b_val/2), a_val, b_val, linewidth=3, edgecolor='#2980b9', facecolor='#d4e6f1')
                                ax.add_patch(rect)
                                max_dim = max(a_val, b_val)
                                ax.set_xlim(-max_dim/2 - max_dim*0.3, max_dim/2 + max_dim*0.3)
                                ax.set_ylim(-max_dim/2 - max_dim*0.3, max_dim/2 + max_dim*0.3)
                                ax.set_aspect('equal'); ax.axis('off')
                                ax.text(0, -b_val/2 - max_dim*0.1, f"A: {a_val} cm", ha='center', fontweight='bold')
                                ax.text(-a_val/2 - max_dim*0.1, 0, f"B: {b_val} cm", va='center', rotation=90, fontweight='bold')
                                st.pyplot(fig)
                                
                        elif "Dia1" in req_fields and diam:
                            d_val = float(str(diam).replace(',', '.'))
                            if d_val > 0:
                                fig, ax = plt.subplots(figsize=(3, 3))
                                fig.patch.set_alpha(0.0); ax.patch.set_alpha(0.0)
                                circulo = patches.Circle((0, 0), d_val/2, linewidth=3, edgecolor='#27ae60', facecolor='#d5f5e3')
                                ax.add_patch(circulo)
                                ax.set_xlim(-d_val/2 - d_val*0.3, d_val/2 + d_val*0.3)
                                ax.set_ylim(-d_val/2 - d_val*0.3, d_val/2 + d_val*0.3)
                                ax.set_aspect('equal'); ax.axis('off')
                                ax.text(0, -d_val/2 - d_val*0.1, f"Ø: {d_val} cm", ha='center', fontweight='bold')
                                st.pyplot(fig)
                        else:
                            st.info("💡 Ingresa medidas para ver el plano de fabricación.")
                    except ValueError:
                        st.caption("⏳ Esperando medidas válidas...")

            max_dim_cm = 0.0
            for val in [l_a, l_b, l_c, l_d, diam, diam2]:
                if val:
                    try: max_dim_cm = max(max_dim_cm, float(str(val).replace(',', '.')))
                    except: pass
            
            max_mm = max_dim_cm * 10
            esp_smacna = calcular_espesor_por_presion(max_mm, presion_sel)

            cw1, cw2, cw3 = st.columns(3)
            with cw1:
                key_esp = f"esp_dyn_cli_{desc_m}_{esp_smacna}_{presion_sel}"
                esp_m = st.number_input("Espesor (mm)", min_value=0.0, value=float(esp_smacna), step=0.1, key=key_esp)
                st.caption(f"📏 Sugerido para {presion_sel}: **{esp_smacna} mm**")
                
            with cw2:
                peso_teorico = calcular_peso_teorico(desc_m, l_a, l_b, l_c, l_d, l_h, diam, diam2, esp_m)
                if peso_teorico > 0:
                    peso_mostrar = peso_teorico * cant_m
                    lbl_ayuda = f"🧮 Cálculo Teórico"
                else:
                    conn_h = get_connection(); c_h = conn_h.cursor()
                    c_h.execute("SELECT peso_total, cantidad FROM items_pedido WHERE upper(descripcion)=? AND cantidad>0 AND peso_total>0", (desc_m.upper().strip(),))
                    rows = c_h.fetchall()
                    conn_h.close()
                    peso_hist = sum([r[0]/r[1] for r in rows])/len(rows) if rows else 0.0
                    peso_mostrar = peso_hist * cant_m
                    lbl_ayuda = f"💡 IA Historial" if peso_hist > 0 else "Sin datos para estimar"

                key_peso = f"peso_dyn_{desc_m}_{peso_mostrar}_{cant_m}"
                peso_m = st.number_input("⚖️ Peso Estimado (Kg)", min_value=0.0, value=float(peso_mostrar), format="%.2f", key=key_peso)
                st.caption(lbl_ayuda)
            
            with cw3:
                st.markdown("<br>", unsafe_allow_html=True)
                if st.button("➕ Agregar Pieza a la Lista", use_container_width=True):
                    NOMBRES_CAMPOS = {
                        "A": "Lado A", "B": "Lado B", "C": "Lado C", "D": "Lado D", "d": "Desviación d",
                        "H": "Altura/Largo H", "Dia1": "Diámetro 1", "Dia2": "Diámetro 2", 
                        "Angulo": "Ángulo", "Casquetes": "N° Casquetes", "Simetria": "Simetría", 
                        "Entrada": "Unión Entrada", "Salida": "Unión Salida", "Radio": "Radio"
                    }
                    campos_llenos = {
                        "A": l_a, "B": l_b, "C": l_c, "D": l_d, "d": l_d_desv,
                        "H": l_h, "Dia1": diam, "Dia2": diam2, "Angulo": ang,
                        "Casquetes": casq, "Simetria": sim, "Entrada": u_ent, "Salida": u_sal,
                        "Radio": radio
                    }
                    
                    faltan = []
                    if opcion_desc not in ["Pieza especial", "Otra (Escribir manual)", "Seleccione..."]:
                        for req in req_fields:
                            if desc_m == "Pleno" and req in ["C", "D"]: continue 
                            if desc_m in ["Caja Difusora", "Caja Difusora Esp."] and req == "Dia1": continue 
                            if not str(campos_llenos.get(req, "")).strip(): faltan.append(NOMBRES_CAMPOS.get(req, req))
                    
                    if not desc_m.strip(): st.error("❌ Debes escribir o seleccionar el nombre de la pieza.")
                    elif faltan: st.error(f"❌ Faltan datos obligatorios para '{desc_m}': **{', '.join(faltan)}**")
                    else:
                        pu, tot, un, ori = buscar_precio_logica_cliente(desc_m, cant_m, peso_m, df_precios_m, mat_manual)
                        
                        dims_str = []
                        if l_a: dims_str.append(f"A:{l_a}cm")
                        if l_b: dims_str.append(f"B:{l_b}cm")
                        if l_c: dims_str.append(f"C:{l_c}cm")
                        if l_d: dims_str.append(f"D:{l_d}cm")
                        if l_d_desv: dims_str.append(f"d:{l_d_desv}cm")
                        if radio: dims_str.append(f"R:{radio}cm")
                        if l_h: dims_str.append(f"H:{l_h}cm")
                        
                        if diam and diam2: dims_str.append(f"Ø1:{diam} Ø2:{diam2}cm")
                        elif diam: dims_str.append(f"Ø:{diam}cm")
                        
                        partes_str = []
                        if dims_str: partes_str.append("Dim: " + " ".join(dims_str))
                        if ang: partes_str.append(f"Ang: {ang}°")
                        if casq: partes_str.append(f"Casq: {casq}")
                        if u_ent or u_sal: 
                            uniones = f"{u_ent} / {u_sal}".strip(" /")
                            partes_str.append(f"Unión: {uniones}")
                        if sim: partes_str.append(f"Simetría: {sim}")
                        
                        texto_final_medidas = " | ".join(partes_str)
                        
                        def a_float(val):
                            try: return float(str(val).replace(',', '.').strip())
                            except: return 0.0

                        st.session_state.carrito_cliente.append({
                            "item_num": len(st.session_state.carrito_cliente) + 1,
                            "Descripción": desc_m.strip(), "Cantidad": cant_m, "Espesor": esp_m,
                            "Kg": peso_m, "Detalles/Medidas": texto_final_medidas, "material": mat_manual,
                            "unidad_cobro": un, "precio_unitario": pu, "total_linea": tot, "origen_precio": ori,
                            # --- NUEVOS CAMPOS PARA EL CÁLCULO DE MONTAJE ---
                            "tipo": desc_m.strip(),
                            "ancho_cm": a_float(l_a),
                            "alto_cm": a_float(l_b),
                            "largo_cm": a_float(l_h),
                            "cantidad": cant_m,
                            "union_entrada": u_ent,
                            "union_salida": u_sal
                        })
                        st.success(f"✅ Pieza agregada exitosamente.")
                        st.rerun()

        st.divider()
        st.markdown("#### 📋 2. Resumen de Tu Pedido")
        
        if len(st.session_state.carrito_cliente) > 0:
            df_carrito = pd.DataFrame(st.session_state.carrito_cliente)
            st.dataframe(
                df_carrito[['item_num', 'Descripción', 'Detalles/Medidas', 'Cantidad', 'Espesor', 'Kg']], 
                column_config={"item_num": "Ítem N°"}, use_container_width=True, hide_index=True
            )

            col_b1, col_b2 = st.columns([1, 4])
            with col_b1:
                if st.button("🗑️ Borrar Última Pieza"):
                    st.session_state.carrito_cliente.pop()
                    st.rerun()

            peso_total_carrito = df_carrito['Kg'].sum()
            neto_total_carrito = df_carrito['total_linea'].sum()
            st.markdown(f"### ⚖️ Peso Estimado Total: {peso_total_carrito:,.2f} Kg")

            # --- NUEVO: CÁLCULO DE MATERIALES DE MONTAJE SMACNA ---
            resultado_montaje = calcular_materiales_montaje(st.session_state.carrito_cliente)
            with st.expander("📦 Materiales de Montaje Estimados (Kit Terreno SMACNA)", expanded=True):
                res = resultado_montaje["resumen_linea"]
                st.info(
                    f"**Línea de Montaje:** {res['total_piezas']} piezas en total | "
                    f"{res['juntas_estimadas']} juntas TDF de acople | "
                    f"{res['trapecios_soporte']} trapecios de soportería estimados."
                )
                df_materiales = pd.DataFrame(resultado_montaje["materiales"])
                st.dataframe(
                    df_materiales,
                    column_config={
                        "item": "Material",
                        "cantidad": st.column_config.NumberColumn("Cantidad", format="%.1f"),
                        "unidad": "Unidad",
                        "especificacion": "Especificación Técnica / Norma"
                    },
                    use_container_width=True,
                    hide_index=True
                )

            filas_aisl = []
            total_m2_aisl = 0.0
            for idx, item in enumerate(st.session_state.carrito_cliente, start=1):
                m2_item = calcular_superficie_item_m2(item)
                total_m2_aisl += m2_item
                filas_aisl.append({
                    "Ítem": item.get("item_num", idx),
                    "Descripción": item.get("Descripción", item.get("tipo", "Pieza")),
                    "Medidas": item.get("Detalles/Medidas", ""),
                    "Cantidad": item.get("Cantidad", item.get("cantidad", 1)),
                    "Aislación (m²)": m2_item,
                })

            if filas_aisl:
                st.markdown("##### 🧊 Aislación Exterior Estimada por Ítem (m²)")
                st.dataframe(
                    pd.DataFrame(filas_aisl),
                    column_config={
                        "Cantidad": st.column_config.NumberColumn("Cant.", format="%.0f"),
                        "Aislación (m²)": st.column_config.NumberColumn("Aislación (m²)", format="%.2f"),
                    },
                    use_container_width=True,
                    hide_index=True
                )
                st.caption(
                    f"**Total superficie exterior para aislación:** {total_m2_aisl:,.2f} m² "
                    f"(con 10%–15% de holgura/traslape: {total_m2_aisl * 1.10:,.1f} – {total_m2_aisl * 1.15:,.1f} m²)."
                )

            st.markdown("#### 📝 Información Adicional")
            comentarios_manual = st.text_area("Comentarios u Observaciones del Pedido", placeholder="Ej: Entregar por acceso lateral...", key="obs_m_cli_bottom")

            if st.button("🚀 Confirmar y Enviar Pedido al Taller", type="primary"):
                conn = get_connection(); c = conn.cursor()
                flim = pd.Timestamp(datetime.now()) + BusinessDay(5)
                fuente_guardado = "Portal Cliente (Manual)"
                if aislacion_manual: fuente_guardado += " (Aislación)"
                if forro_metalico_manual: fuente_guardado += " (Forro Metálico)"
                
                if len(st.session_state.tf_usuario) > 1:
                    obra_final = obra_manual
                    idx = st.session_state.obra_usuario.index(obra_final)
                    tf_final = st.session_state.tf_usuario[idx]
                    ceco_final = st.session_state.ceco_usuario[idx]
                elif len(st.session_state.tf_usuario) == 1:
                    obra_final = st.session_state.obra_usuario[0]
                    tf_final = st.session_state.tf_usuario[0]
                    ceco_final = st.session_state.ceco_usuario[0]
                else:
                    tf_final = tf_manual
                    obra_final = obra_manual
                    ceco_final = ceco_manual

                numero_oficial = obtener_siguiente_correlativo_obra(obra_final, tf_final)
                
                c.execute("INSERT INTO pedidos (num_pedido, tf, obra_codigo, ceco, quien_envia, fuente, fecha_recepcion, fecha_limite, total_neto_estimado, kg_estimados, kg_reales, m2_totales, estado, estado_plazo, nivel_urgencia, ruta_excel, observaciones, men) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                         (numero_oficial, tf_final, obra_final, ceco_final, st.session_state.nombre_usuario, fuente_guardado, datetime.now(), flim.date(), neto_total_carrito, peso_total_carrito, 0, 0, 'Pendiente', 'En Proceso', 'Normal', "Generado Manualmente", comentarios_manual, men_manual))
                pid = c.lastrowid

                # 🚀 Calculamos el ID más alto antes de guardar las piezas del supervisor
                c.execute("SELECT COALESCE(MAX(id), 0) FROM items_pedido")
                ultimo_id_item = int(c.fetchone()[0])
                
                query_items_cliente = """
                INSERT INTO items_pedido 
                (id, pedido_id, item_numero, descripcion, cantidad, peso_total, espesor, material, unidad_cobro, precio_unitario, total_linea, origen_precio, detalles)
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                """

                for r in st.session_state.carrito_cliente:
                    ultimo_id_item += 1  # Le sumamos 1 al ID en cada pieza
                    
                    # Extraemos los detalles por si el supervisor escribió algo
                    detalles_sup = str(r.get('Detalles/Medidas', r.get('detalles', ''))).strip()
                    if detalles_sup in ['None', 'nan', '']: detalles_sup = ""
                    
                    # Guardamos la pieza inyectando el ID generado
                    c.execute(query_items_cliente, (
                        ultimo_id_item, 
                        pid, 
                        r['item_num'], 
                        r['Descripción'], 
                        r['Cantidad'], 
                        r['Kg'], 
                        r['Espesor'], 
                        r['material'], 
                        r['unidad_cobro'], 
                        r['precio_unitario'], 
                        r['total_linea'], 
                        r.get('origen_precio', ''), 
                        detalles_sup
                    ))
                
                conn.commit(); conn.close()
                st.session_state.carrito_cliente = [] 
                    
                st.success(f"✅ ¡Pedido enviado con éxito al Taller! Se asignó el folio oficial: {numero_oficial}")
                st.balloons() 
                    
                import time
                time.sleep(2.5) 
                    
                st.rerun() 
        else: st.info("No hay piezas en este pedido todavía.")
    st.stop()


# ====================================================================
# VISTA EXCLUSIVA PARA ADMINISTRADOR Y GERENCIA (CENTRO DE COMANDO)
# ====================================================================
if st.session_state.rol in ["gerencia", "Visor"]:
    st.markdown("""
        <style>
            [data-testid="stSidebar"] {display: none !important;}
            [data-testid="collapsedControl"] {display: none !important;}
        </style>
    """, unsafe_allow_html=True)

st.markdown("<h1 style='color: #2c3e50;'>🏢 Centro de Comando Gerencial</h1>", unsafe_allow_html=True)
st.caption("Visión global de Producción y Mantenimiento de Activos.")

# --- TABS DE GERENCIA: SOLO DASHBOARD ---
tabs_admin = st.tabs(["📊 Dashboard de Producción"])

with tabs_admin[0]:
    st.subheader("🚥 Estatus de Fabricación en Taller")
    try:
        conn_estatus = get_connection()
        df_estatus = pd.read_sql("SELECT num_pedido, obra_codigo, quien_envia, estado, nivel_urgencia, fecha_recepcion, fecha_termino, estado_despacho FROM pedidos", conn_estatus)
        conn_estatus.close()

        if not df_estatus.empty:
            if 'estado_despacho' not in df_estatus.columns: df_estatus['estado_despacho'] = 'En Taller'
            df_estatus['estado_despacho'] = df_estatus['estado_despacho'].fillna('En Taller')
            
            df_pend = df_estatus[df_estatus['estado'] == 'Pendiente'].copy()
            if not df_pend.empty:
                df_pend['sort_urgencia'] = df_pend['nivel_urgencia'].apply(lambda x: 0 if str(x) == 'ALTA' else 1)
                df_pend['fecha_recepcion_dt'] = pd.to_datetime(df_pend['fecha_recepcion'], format='mixed', errors='coerce')
                df_pend = df_pend.sort_values(by=['sort_urgencia', 'fecha_recepcion_dt'])
                
        # --- NUEVA FUNCIÓN PARA FORMATEAR DETALLES (ALTURA ESTRICTA PARA 3 PEDIDOS) ---
        def obtener_detalle_tarjetas(df_filtrado, texto_vacio):
            if df_filtrado.empty:
                return (
                    "<div style='background-color: rgba(255,255,255,0.4); border: 1px solid rgba(0,0,0,0.1); border-radius: 6px; padding: 10px; height: 145px; display: flex; align-items: center; justify-content: center;'>"
                    f"<span style='color: #666; font-style: italic;'>{texto_vacio}</span>"
                    "</div>"
                )
            
            detalles = []
            for _, row in df_filtrado.iterrows():
                ot = str(row.get('num_pedido', ''))
                obra = str(row.get('obra_codigo', 'N/A'))
                solicitante = str(row.get('quien_envia', ''))
                
                if solicitante in ["<NA>", "nan", "NaN", "None", "", "N/A"]:
                    solicitante = "No registrado"
                
                item = (
                    "<div style='margin-bottom: 6px; padding-bottom: 6px; border-bottom: 1px solid rgba(0,0,0,0.08); line-height: 1.2;'>"
                    f"<span style='font-size: 13px; color: #111;'><b>{ot}</b> | 👤 {solicitante}</span><br>"
                    f"<span style='font-size: 11px; color: #555;'>🏢 {obra}</span>"
                    "</div>"
                )
                detalles.append(item)
                
            # 'height: 145px' asegura la medida exacta para 3 pedidos antes de activar el scroll
            return (
                "<div style='background-color: rgba(255,255,255,0.5); border: 1px solid rgba(0,0,0,0.15); border-radius: 6px; padding: 8px 8px 0px 8px; box-shadow: inset 0px 2px 4px rgba(0,0,0,0.04); height: 145px; overflow-y: auto; margin-top: 5px;'>"
                f"{''.join(detalles)}"
                "</div>"
            )
        
            detalles.append(item)
                
            # Contenedor con marco visual claro para el área de scroll
            return f"""
            <div style='background-color: rgba(255,255,255,0.5); border: 1px solid rgba(0,0,0,0.15); border-radius: 6px; padding: 8px 8px 0px 8px; box-shadow: inset 0px 2px 4px rgba(0,0,0,0.04); max-height: 180px; overflow-y: auto; margin-top: 5px;'>
                {''.join(detalles)}
            </div>
            """

        # --- CÁLCULO DE CANTIDADES Y TEXTOS ---
        df_cola = df_pend.iloc[5:] if len(df_pend) > 5 else pd.DataFrame()
        df_proc = df_pend.head(5)
        
        pendientes_count = len(df_cola)
        en_proceso_count = len(df_proc)
        
        texto_cola = obtener_detalle_tarjetas(df_cola, "A la espera de corte")
        texto_en_proceso = obtener_detalle_tarjetas(df_proc, "Ninguno en máquina")

        df_listos = df_estatus[(df_estatus['estado'] == 'Terminado') & (df_estatus['estado_despacho'] != 'Despachado')]
        listos_count = len(df_listos)
        texto_listos = obtener_detalle_tarjetas(df_listos, "Esperando retiro")

        hoy_estatus = datetime.now()
        inicio_semana = (hoy_estatus - timedelta(days=hoy_estatus.weekday())).date()
        df_desp = df_estatus[(df_estatus['estado'] == 'Terminado') & (df_estatus['estado_despacho'] == 'Despachado')].copy()
        df_desp['fecha_termino_dt'] = pd.to_datetime(df_desp['fecha_termino'], format='mixed', errors='coerce').dt.date
        df_despachados_semana = df_desp[df_desp['fecha_termino_dt'] >= inicio_semana]
        despachados_semana = len(df_despachados_semana)
        texto_despachados = obtener_detalle_tarjetas(df_despachados_semana, "Entregados esta semana")

        # --- DIBUJADO DE LAS TARJETAS HTML (SIMETRÍA ABSOLUTA) ---
        c_est1, c_est2, c_est3, c_est4 = st.columns(4)
        
        c_est1.markdown(f'''
        <div style="background-color:#f8d7da; padding:15px; border-radius:10px; border-left:5px solid #dc3545; height:220px; display:flex; flex-direction:column; justify-content: flex-start;">
            <div style="display: flex; justify-content: space-between; align-items: baseline; margin-bottom: 10px;">
                <h5 style="margin:0; color: #dc3545;">⏳ En Cola</h5>
                <h2 style="margin:0; font-weight: 800; color: #dc3545;">{pendientes_count}</h2>
            </div>
            {texto_cola}
        </div>
        ''', unsafe_allow_html=True)

        c_est2.markdown(f'''
        <div style="background-color:#fff3cd; padding:15px; border-radius:10px; border-left:5px solid #ffc107; height:220px; display:flex; flex-direction:column; justify-content: flex-start;">
            <div style="display: flex; justify-content: space-between; align-items: baseline; margin-bottom: 10px;">
                <h5 style="margin:0; color: #856404;">⚙ En Proceso</h5>
                <h2 style="margin:0; font-weight: 800; color: #856404;">{en_proceso_count}</h2>
            </div>
            {texto_en_proceso}
        </div>
        ''', unsafe_allow_html=True)
        
        c_est3.markdown(f'''
        <div style="background-color:#d4edda; padding:15px; border-radius:10px; border-left:5px solid #28a745; height:220px; display:flex; flex-direction:column; justify-content: flex-start;">
            <div style="display: flex; justify-content: space-between; align-items: baseline; margin-bottom: 10px;">
                <h5 style="margin:0; color: #155724;">📦 Listos</h5>
                <h2 style="margin:0; font-weight: 800; color: #155724;">{listos_count}</h2>
            </div>
            {texto_listos}
        </div>
        ''', unsafe_allow_html=True)
        
        c_est4.markdown(f'''
        <div style="background-color:#d1ecf1; padding:15px; border-radius:10px; border-left:5px solid #17a2b8; height:220px; display:flex; flex-direction:column; justify-content: flex-start;">
            <div style="display: flex; justify-content: space-between; align-items: baseline; margin-bottom: 10px;">
                <h5 style="margin:0; color: #0c5460;">🚚 Despachados</h5>
                <h2 style="margin:0; font-weight: 800; color: #0c5460;">{despachados_semana}</h2>
            </div>
            {texto_despachados}
        </div>
        ''', unsafe_allow_html=True)
    except Exception as e: st.error(f"Error cargando estatus: {e}")
        
    st.divider()

    st.subheader("📈 Rendimiento de Producción (EDP)")
    st.caption("Seleccione el rango de fechas para actualizar los indicadores y gráficos.")

    hoy = datetime.now()
    if hoy.day <= 20: 
        f_fin_def = date(hoy.year, hoy.month, 20)
        f_ini_def = (date(hoy.year, hoy.month, 1) - timedelta(days=1)).replace(day=21)
    else: 
        f_ini_def = date(hoy.year, hoy.month, 21)
        next_m = hoy.month+1 if hoy.month<12 else 1
        next_y = hoy.year if hoy.month<12 else hoy.year+1
        f_fin_def = date(next_y, next_m, 20)

    col_f1, col_f2 = st.columns(2)
    f_ini = col_f1.date_input("🗓️ Inicio de Periodo", value=f_ini_def)
    f_fin = col_f2.date_input("🗓️ Fin de Periodo", value=f_fin_def)

    try:
        conn_p = get_connection()
        df_ped = pd.read_sql("SELECT * FROM pedidos WHERE estado='Terminado'", conn_p)
        df_items = pd.read_sql("SELECT * FROM items_pedido", conn_p)
        
        # 🔥 ESCUDO DE LIMPIEZA CONTRA ESPACIOS OCULTOS
        df_ped.columns = [str(c).lower().strip() for c in df_ped.columns]
        df_items.columns = [str(c).lower().strip() for c in df_items.columns]

        if 'num_pedido' in df_ped.columns:
            df_ped['num_pedido'] = df_ped['num_pedido'].astype(str).str.strip().str.upper()
        if 'num_pedido' in df_items.columns:
            df_items['num_pedido'] = df_items['num_pedido'].astype(str).str.strip().str.upper()
            
        conn_p.close()
        
        if not df_ped.empty:
            df_ped['fecha_termino'] = pd.to_datetime(df_ped['fecha_termino'], format='mixed', errors='coerce').dt.date
            mask = (df_ped['fecha_termino'] >= f_ini) & (df_ped['fecha_termino'] <= f_fin)
            df_ped_filtrado = df_ped[mask].copy()
            
            if not df_ped_filtrado.empty:
                df_full = pd.merge(df_items, df_ped_filtrado, left_on='pedido_id', right_on='id')
                
                df_full['factor'] = np.where(
                    (df_full['kg_reales'] > 0) & (df_full['kg_estimados'] > 0),
                    df_full['kg_reales'] / df_full['kg_estimados'],
                    1.0
                )
                df_full['peso_ajustado'] = df_full['peso_total'] * df_full['factor']

                mask_un = df_full['unidad_cobro'].str.lower() == 'un'
                df_full['total_linea_ajustado'] = df_full['total_linea']
                df_full.loc[~mask_un, 'total_linea_ajustado'] *= df_full.loc[~mask_un, 'factor']
                
                total_kilos = df_ped_filtrado['kg_reales'].sum()
                valor_edp = df_full['total_linea_ajustado'].sum()

                st.markdown("<br>", unsafe_allow_html=True)
                kpi_col1, kpi_col2 = st.columns(2)
                
                html_card_1 = f"""
                <div style="background: linear-gradient(135deg, #1e3c72 0%, #2a5298 100%); padding: 25px; border-radius: 15px; color: white; text-align: center; box-shadow: 0 4px 6px rgba(0,0,0,0.1);">
                    <h3 style="margin:0; font-size: 20px; font-weight: normal;">⚖️ Kilos Totales Fabricados</h3>
                    <h1 style="margin:5px 0 0 0; font-size: 40px; font-weight: bold;">{total_kilos:,.1f} Kg</h1>
                </div>
                """
                html_card_2 = f"""
                <div style="background: linear-gradient(135deg, #11998e 0%, #38ef7d 100%); padding: 25px; border-radius: 15px; color: white; text-align: center; box-shadow: 0 4px 6px rgba(0,0,0,0.1);">
                    <h3 style="margin:0; font-size: 20px; font-weight: normal;">💰 Valorización Real (EDP)</h3>
                    <h1 style="margin:5px 0 0 0; font-size: 40px; font-weight: bold;">$ {valor_edp:,.0f}</h1>
                </div>
                """
                kpi_col1.markdown(html_card_1, unsafe_allow_html=True)
                kpi_col2.markdown(html_card_2, unsafe_allow_html=True)
                st.markdown("<br>", unsafe_allow_html=True)
                
                col_g1, col_g2 = st.columns(2)
                with col_g1:
                    st.markdown("##### 🏢 Kilos por Obra (Desglose: Terminados + Parciales)")

                    conn_g = get_connection()
                    try:
                        df_base_g1 = pd.read_sql(
                            """
                            WITH parc AS (
                                SELECT pedido_id,
                                       SUM(COALESCE(kilos, 0)) AS kg_parciales
                                FROM entregas_parciales
                                WHERE fecha::date BETWEEN ? AND ?
                                GROUP BY pedido_id
                            )
                            SELECT p.id,
                                   TRIM(COALESCE(p.obra_codigo, '')) AS obra_codigo,
                                   p.estado,
                                   COALESCE(p.kg_reales, 0) AS kg_reales,
                                   COALESCE(pa.kg_parciales, 0) AS kg_parciales
                            FROM pedidostf p
                            LEFT JOIN parc pa ON pa.pedido_id = p.id
                            WHERE (
                                    LOWER(TRIM(COALESCE(p.estado, ''))) = 'terminado'
                                    AND p.fecha_termino::date BETWEEN ? AND ?
                                  )
                               OR COALESCE(pa.kg_parciales, 0) > 0
                            """,
                            conn_g,
                            params=[f_ini, f_fin, f_ini, f_fin],
                        )

                        ids_ped_g1 = (
                            df_base_g1["id"].dropna().unique().tolist()
                            if not df_base_g1.empty
                            else []
                        )

                        df_mat_items = pd.DataFrame(
                            columns=["pedido_id", "material", "peso_items"]
                        )
                        if ids_ped_g1:
                            placeholders = ",".join(["?"] * len(ids_ped_g1))
                            df_mat_items = pd.read_sql(
                                f"""
                                SELECT pedido_id,
                                       COALESCE(NULLIF(TRIM(material), ''), 'Galvanizado') AS material,
                                       SUM(COALESCE(peso_total, 0)) AS peso_items
                                FROM items_pedido
                                WHERE pedido_id IN ({placeholders})
                                GROUP BY pedido_id, material
                                """,
                                conn_g,
                                params=ids_ped_g1,
                            )
                    finally:
                        conn_g.close()

                    if not df_base_g1.empty:
                        df_base_g1["id"] = pd.to_numeric(df_base_g1["id"], errors="coerce")
                        df_base_g1["kg_reales"] = pd.to_numeric(
                            df_base_g1["kg_reales"], errors="coerce"
                        ).fillna(0.0)
                        df_base_g1["kg_parciales"] = pd.to_numeric(
                            df_base_g1["kg_parciales"], errors="coerce"
                        ).fillna(0.0)

                        es_terminado = (
                            df_base_g1["estado"].astype(str).str.strip().str.lower()
                            == "terminado"
                        )
                        df_base_g1["kg_avance"] = np.where(
                            es_terminado,
                            np.maximum(df_base_g1["kg_reales"], df_base_g1["kg_parciales"]),
                            df_base_g1["kg_parciales"],
                        )
                        df_base_g1 = df_base_g1[df_base_g1["kg_avance"] > 0]

                        if not df_mat_items.empty:
                            df_mat_items["pedido_id"] = pd.to_numeric(
                                df_mat_items["pedido_id"], errors="coerce"
                            )
                            df_mat_items["peso_items"] = pd.to_numeric(
                                df_mat_items["peso_items"], errors="coerce"
                            ).fillna(0.0)
                            df_mat_items["material"] = (
                                df_mat_items["material"]
                                .fillna("Galvanizado")
                                .astype(str)
                                .str.strip()
                                .replace(
                                    {"": "Galvanizado", "None": "Galvanizado", "nan": "Galvanizado"}
                                )
                            )
                            df_mat_items = df_mat_items.groupby(
                                ["pedido_id", "material"], as_index=False
                            )["peso_items"].sum()

                            tot_ped = df_mat_items.groupby("pedido_id")["peso_items"].transform(
                                "sum"
                            )
                            df_mat_items["factor"] = 0.0
                            mask_pos = tot_ped > 0
                            df_mat_items.loc[mask_pos, "factor"] = (
                                df_mat_items.loc[mask_pos, "peso_items"] / tot_ped[mask_pos]
                            )

                            df_merge = df_base_g1.merge(
                                df_mat_items[["pedido_id", "material", "factor"]],
                                left_on="id",
                                right_on="pedido_id",
                                how="left",
                            )
                            sin_desglose = df_merge["material"].isna()
                            df_merge.loc[sin_desglose, "material"] = "Galvanizado"
                            df_merge.loc[sin_desglose, "factor"] = 1.0

                            suma_fact = df_merge.groupby("id")["factor"].transform("sum")
                            cero_fact = suma_fact <= 0
                            df_merge.loc[cero_fact, "factor"] = 1.0
                            df_merge.loc[
                                cero_fact & (df_merge["material"] != "Galvanizado"), "factor"
                            ] = 0.0

                            df_merge["kg_material"] = df_merge["kg_avance"] * df_merge["factor"]
                            df_obras = (
                                df_merge.groupby(["obra_codigo", "material"], as_index=False)[
                                    "kg_material"
                                ]
                                .sum()
                                .rename(columns={"kg_material": "kg_avance"})
                            )
                        else:
                            df_obras = (
                                df_base_g1.assign(material="Galvanizado")
                                .groupby(["obra_codigo", "material"], as_index=False)["kg_avance"]
                                .sum()
                            )

                        df_obras = df_obras[df_obras["kg_avance"] > 0]
                        orden_obras = (
                            df_obras.groupby("obra_codigo")["kg_avance"]
                            .sum()
                            .sort_values(ascending=False)
                            .index.tolist()
                        )

                        base_obras = alt.Chart(df_obras).encode(
                            x=alt.X(
                                "obra_codigo:N",
                                title="Obra",
                                sort=orden_obras,
                                axis=alt.Axis(labelAngle=-45),
                            ),
                            xOffset=alt.XOffset("material:N"),
                            y=alt.Y("kg_avance:Q", title="Kg Avance (EDP + Parciales)"),
                            color=alt.Color("material:N", title="Material"),
                            tooltip=[
                                "obra_codigo",
                                "material",
                                alt.Tooltip("kg_avance:Q", format=",.1f"),
                            ],
                        )
                        chart_obras = base_obras.mark_bar(
                            cornerRadiusTopLeft=5, cornerRadiusTopRight=5
                        )
                        text_obras = base_obras.mark_text(
                            align="center",
                            baseline="bottom",
                            dy=-5,
                            fontSize=11,
                            fontWeight="bold",
                        ).encode(text=alt.Text("kg_avance:Q", format=".0f"))

                        st.altair_chart(
                            (chart_obras + text_obras).properties(height=350),
                            use_container_width=True,
                        )
                    else:
                        st.info("No hay kilos terminados ni entregas parciales en este periodo.")
                with col_g2:
                    st.markdown("##### 📈 Evolución Diaria de Entrega")
                    df_timeline = df_ped_filtrado.groupby('fecha_termino')['kg_reales'].sum().reset_index()
                    chart_line = alt.Chart(df_timeline).mark_area(
                        line={'color':'#2980b9'},
                        color=alt.Gradient(gradient='linear', stops=[alt.GradientStop(color='#3498db', offset=0), alt.GradientStop(color='rgba(255,255,255,0)', offset=1)], x1=1, x2=1, y1=1, y2=0)
                    ).encode(
                        x=alt.X('fecha_termino:T', title='Fecha de Cierre'), y=alt.Y('kg_reales:Q', title='Kilos Terminados'),
                        tooltip=[alt.Tooltip('fecha_termino:T', title='Fecha', format='%d-%m-%Y'), alt.Tooltip('kg_reales:Q', title='Kilos')]
                    ).properties(height=350).interactive()
                    points = alt.Chart(df_timeline).mark_circle(size=60, color='#e74c3c').encode(x='fecha_termino:T', y='kg_reales:Q', tooltip=[alt.Tooltip('fecha_termino:T', title='Fecha', format='%d-%m-%Y'), alt.Tooltip('kg_reales:Q', title='Kilos')])
                    text_line = alt.Chart(df_timeline).mark_text(align='center', baseline='bottom', dy=-10, fontSize=12, fontWeight='bold', color='#2c3e50').encode(x='fecha_termino:T', y='kg_reales:Q', text=alt.Text('kg_reales:Q', format='.0f'))
                    st.altair_chart(chart_line + points + text_line, use_container_width=True)
            else: st.info(f"No hay pedidos terminados registrados entre el {f_ini.strftime('%d/%m/%Y')} y el {f_fin.strftime('%d/%m/%Y')}.")
        else: st.warning("No hay pedidos en la base de datos de Producción.")
    except Exception as e: st.error(f"Error cargando dashboard de producción: {e}")

    st.divider()

# ====================================================================================
# 📱 MENÚ DE SELECCIÓN MANUAL (Para PC, supervisores o navegación sin QR)
# ====================================================================================
with st.expander("🚀 SELECCIONAR MÁQUINA MANUALMENTE (Para PC o sin QR)", expanded=False):
    st.markdown("Selecciona el equipo que vas a inspeccionar para abrir su formulario:")
    try:
        conn_m = get_connection()
        lista_maquinas = pd.read_sql("SELECT nombre FROM maquinas ORDER BY nombre", conn_m)['nombre'].tolist()
        conn_m.close()
    except Exception:
        lista_maquinas = ["CILINDRADORA_1", "CNC_1_PLASMA", "COILINE", "PLEGADORA_1", "GUILLOTINA_1"]
        
    maquina_elegida = st.selectbox("Seleccione Máquina Activa:", ["-- Selecciona una máquina --"] + lista_maquinas, key="selector_manual_principal")
    
    if maquina_elegida != "-- Selecciona una máquina --":
        if st.button("📝 Abrir Checklist Seleccionado", use_container_width=True, type="primary"):
            st.session_state["maquina_seleccionada_qr"] = maquina_elegida
            st.switch_page("pages/02_Mantencion.py")
st.divider()


# ====================================================================================
# 👷 ESTADO HISTÓRICO DE ACTIVOS DEL TALLER (Con buscador de fotos y reparado)
# ====================================================================================
st.subheader("👷 Estado Histórico de Activos del Taller")
st.caption("Selecciona un día para ver cómo estaban las máquinas en esa fecha exacta.")
fecha_foto = st.date_input("📸 Fecha de Evaluación de Máquinas", value=datetime.now().date())

try:
    conn_m = get_connection()
    df_maq = pd.read_sql("SELECT id, nombre, foto_path FROM maquinas", conn_m)
    df_insp = pd.read_sql("SELECT maquina_id, fecha_hora, repuesto_necesario FROM registros_inspeccion ORDER BY fecha_hora DESC", conn_m)
    conn_m.close()
    
    if not df_maq.empty:
        inicio_semana_foto = fecha_foto - timedelta(days=fecha_foto.weekday())
        
        # 🔑 CORRECCIÓN CLAVE: Convertimos las fechas a planas quitando el formato UTC de Supabase para evitar el choque
        df_insp['fecha_dt'] = pd.to_datetime(df_insp['fecha_hora'], format='mixed', errors='coerce')
        if df_insp['fecha_dt'].dt.tz is not None:
            df_insp['fecha_dt'] = df_insp['fecha_dt'].dt.tz_convert(None)
            
        limite_tiempo = pd.to_datetime(fecha_foto) + pd.Timedelta(days=1) - pd.Timedelta(seconds=1) 
        df_insp_foto = df_insp[df_insp['fecha_dt'] <= limite_tiempo].copy()
        
        count_op, count_pen, count_falla = 0, 0, 0
        estados_maq = {}
        for _, maq in df_maq.iterrows():
            mid = maq['id']
            recs = df_insp_foto[df_insp_foto['maquina_id'] == mid]
            if recs.empty:
                estados_maq[mid] = {'txt': 'Sin Registros en esa fecha', 'color': '#7f8c8d', 'icon': '⚪'}
                count_pen += 1
            else:
                ultima_inspeccion = recs.iloc[0]
                fecha_ult = ultima_inspeccion['fecha_dt'].date()
                if fecha_ult >= inicio_semana_foto:
                    if ultima_inspeccion['repuesto_necesario'] == 1:
                        estados_maq[mid] = {'txt': 'Con Falla', 'color': '#e74c3c', 'icon': '🔴'}; count_falla += 1
                    else:
                        estados_maq[mid] = {'txt': 'Operativa (Al Día)', 'color': '#27ae60', 'icon': '🟢'}; count_op += 1
                else:
                    estados_maq[mid] = {'txt': 'Revisión Pendiente', 'color': '#f39c12', 'icon': '🟡'}; count_pen += 1

        st.markdown("##### 📊 Resumen del Día Seleccionado")
        c_res1, c_res2, c_res3 = st.columns(3)
        c_res1.metric("🟢 Máquinas Operativas", count_op)
        c_res2.metric("🟡 Revisiones Pendientes", count_pen)
        c_res3.metric("🔴 En Falla", count_falla)
        st.markdown("<br>", unsafe_allow_html=True)
        
        cols = st.columns(4)
        for i, (_, maq) in enumerate(df_maq.iterrows()):
            mid = maq['id']
            stat = estados_maq[mid]
            ruta_img = maq['foto_path']
            
            with cols[i % 4]:
                with st.container(border=True):
                    
                    final_path = None
                    if pd.notna(ruta_img) and str(ruta_img).strip() != "" and os.path.exists(str(ruta_img)):
                        final_path = str(ruta_img)
                    else:
                        dir_actual = os.path.dirname(os.path.abspath(__file__))
                        root_dir = os.path.dirname(dir_actual) if "pages" in dir_actual.lower() else dir_actual
                        carpeta_maquinas = os.path.join(root_dir, "img_maquinas")
                        
                        if os.path.exists(carpeta_maquinas):
                            id_buscado = str(mid).upper().strip()
                            for archivo_disco in os.listdir(carpeta_maquinas):
                                nombre_disco, _ = os.path.splitext(archivo_disco)
                                if nombre_disco.upper().strip() == id_buscado:
                                    final_path = os.path.join(carpeta_maquinas, archivo_disco)
                                    break
                    
                    if final_path:
                        with open(final_path, "rb") as f: 
                            b64 = base64.b64encode(f.read()).decode()
                        st.markdown(f'<img src="data:image/png;base64,{b64}" style="width:100%; height:150px; object-fit:cover; border-radius:5px;">', unsafe_allow_html=True)
                    else: 
                        st.markdown('<div style="width:100%; height:150px; background-color:#ecf0f1; border-radius:5px; display:flex; align-items:center; justify-content:center; color:#bdc3c7; font-weight:bold;">Sin foto</div>', unsafe_allow_html=True)
                    
                    st.markdown(f"**{mid}**")
                    st.markdown(f"<h5>{stat['icon']} <span style='color: {stat['color']};'>{stat['txt']}</span></h5>", unsafe_allow_html=True)
    else: st.info("No hay máquinas registradas en el sistema.")
except Exception as e: st.error(f"Error cargando base de Mantenimiento: {e}")

if st.session_state.rol == "gerencia":
    st.divider()
    st.subheader("📋 Conglomerado Total de Pedidos")
    st.caption("🔒 Modo Solo Lectura: Listado completo histórico de todas las obras.")
    try:
        conn_g = get_connection()
        query_gerencia = """
        SELECT num_pedido as "N° Pedido", tf as "TF", obra_codigo as "Obra", 
        quien_envia as "Solicitante", estado as "Estado", fecha_recepcion as "Ingreso", 
        kg_estimados as "Kg Est.", kg_reales as "Kg Reales" 
        FROM pedidostf ORDER BY id DESC
        """
        df_todos = pd.read_sql(query_gerencia, conn_g)
        conn_g.close()
        st.dataframe(df_todos, use_container_width=True, hide_index=True)
    except Exception as e: st.error(f"Error cargando la base de datos para gerencia: {e}")
import streamlit as st
import pandas as pd
import sqlite3
import os
import tempfile
from fpdf import FPDF
import matplotlib.pyplot as plt
from datetime import datetime, date, timedelta
from pandas.tseries.offsets import BusinessDay
import numpy as np
import urllib.parse 
import altair as alt
import io
import matplotlib.patches as patches
import psycopg2
import re
from PIL import Image
import base64
import os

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

# ==========================================================
# --- FUNCIÓN DE LIMPIEZA DE TEXTO (AGREGAR AQUÍ) ---
# ==========================================================
def limpiar_texto(text):
    if not isinstance(text, str): 
        text = str(text)
    mapping = {"–": "-", "—": "-", "…": "...", "“": '"', "”": '"', "‘": "'", "’": "'"}
    for char, replacement in mapping.items(): 
        text = text.replace(char, replacement)
    return text.encode("latin-1", "replace").decode("latin-1")

# ==========================================================
# --- ESTERILIZADOR DE IMÁGENES PARA FPDF ---
# ==========================================================
def _preparar_imagen_fpdf(ruta_img):
    """Quita transparencias a los PNG y convierte a JPG estándar para que FPDF no colapse."""
    if not ruta_img or not os.path.exists(ruta_img): return None
    try:
        img = Image.open(ruta_img)
        if img.mode in ('RGBA', 'LA', 'P'):
            background = Image.new('RGB', img.size, (255, 255, 255))
            if img.mode == 'RGBA':
                background.paste(img, mask=img.split()[3])
            else:
                background.paste(img)
            img = background
        else:
            img = img.convert('RGB')
        
        safe_path = os.path.join(tempfile.gettempdir(), f"safe_fpdf_{os.path.basename(ruta_img)}.jpg")
        img.save(safe_path, 'JPEG', quality=95)
        return safe_path
    except Exception as e:
        print(f"Error PIL: {e}")
        return None

# ==========================================================
# --- CONFIGURACIÓN DE RUTAS GLOBALES ---
# ==========================================================
BASE_DIR = os.path.dirname(os.path.abspath(__file__))
ROOT_DIR = os.path.dirname(BASE_DIR)
DIR_RECURSOS = os.path.join(ROOT_DIR, 'firma_timbre') 

FIRMA_PATH = os.path.join(DIR_RECURSOS, 'firma.png')
TIMBRE_PATH = os.path.join(DIR_RECURSOS, 'timbre.jpg')
LOGO_PATH = os.path.join(DIR_RECURSOS, 'termofriocopecflux.png')
ISO_PATH = os.path.join(DIR_RECURSOS, 'tfiso.JPG')

CARPETA_EXCELS = os.path.join(ROOT_DIR, 'excels_guardados') 
os.makedirs(CARPETA_EXCELS, exist_ok=True)

CONTRASEÑA_EXCEL = "termofrio" 
PASS_ADMIN_GENERAL = "adminprecios"

# ==========================================================
# --- ADAPTADOR BASE DE DATOS SUPABASE ---
# ==========================================================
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

def get_connection(): 
    return SupabaseSQLAdapter()

# ==========================================================
# --- FUNCIONES DE TEXTO E IMÁGENES ---
# ==========================================================
def generar_pdf_cliente(pedido_num, tf, obra, ceco, solicitante, items_df, kg_est, observaciones="", men="", es_final=False):
    try:
        clean_id = str(pedido_num).replace("/", "-").replace("\\", "-").strip()
        temp_dir = tempfile.gettempdir()
        ruta_pdf = os.path.join(temp_dir, f"Comprobante_{clean_id}.pdf")

        pdf = FPDF(orientation='L', unit='mm', format='A4')
        pdf.add_page()
        
        # 🕵️‍♂️ Buscador inteligente de Timbre
        timbre_real = TIMBRE_PATH
        if os.path.exists(DIR_RECURSOS):
            for f in os.listdir(DIR_RECURSOS):
                if 'timbre' in f.lower():
                    timbre_real = os.path.join(DIR_RECURSOS, f)
                    break

        logo_seguro = _preparar_imagen_fpdf(LOGO_PATH)
        iso_seguro = _preparar_imagen_fpdf(ISO_PATH)
        timbre_seguro = _preparar_imagen_fpdf(timbre_real)
        firma_seguro = _preparar_imagen_fpdf(FIRMA_PATH)

        # --- INSERTAR LOGOS ---
        try:
            if logo_seguro: pdf.image(logo_seguro, x=10, y=8, w=45)
            if iso_seguro: pdf.image(iso_seguro, x=260, y=8, w=20)
        except Exception:
            pass

        # Encabezado
        pdf.set_font("Arial", "B", 14)
        pdf.cell(0, 10, limpiar_texto("ORDEN DE FABRICACIÓN Y DESPACHO - TERMOFRIO"), ln=True, align="C")
        pdf.set_font("Arial", "", 10)
        pdf.cell(0, 8, limpiar_texto(f"Pedido: {pedido_num} | Obra: {obra} | TF: {tf} | CECO: {ceco}"), ln=True, align="C")
        pdf.cell(0, 8, limpiar_texto(f"Solicitante: {solicitante}"), ln=True, align="C")
        pdf.ln(5)

        # Tabla de Contenido
        pdf.set_font("Arial", "B", 9)
        pdf.cell(15, 6, "Item", border=1, align="C")
        pdf.cell(65, 6, "Descripcion", border=1)
        pdf.cell(140, 6, "Medidas y Especificaciones", border=1)
        pdf.cell(15, 6, "Cant.", border=1, align="C")
        pdf.cell(20, 6, "Esp(mm)", border=1, align="C")
        pdf.cell(20, 6, "Kg", border=1, align="C", ln=True)

        pdf.set_font("Arial", "", 9)
        for _, row in items_df.iterrows():
            try: kg_str = f"{float(row.get('peso_total', 0)):.2f}"
            except: kg_str = str(row.get('peso_total', '0'))
            try: esp_str = f"{float(row.get('espesor', 0)):.1f}"
            except: esp_str = str(row.get('espesor', '0'))

            itm = str(row.get('item_numero', row.get('item_num', '')))
            dsc = str(row.get('descripcion', row.get('Descripción', '')))
            
            val_det = row.get('detalles', row.get('Detalles/Medidas', ''))
            if val_det is None or pd.isna(val_det) or str(val_det).lower() in ['none', 'nan']: det = ""
            else: det = str(val_det).strip()
            
            cnt = str(row.get('cantidad', row.get('Cantidad', '')))
            det_str = limpiar_texto(det)

            pdf.cell(15, 6, limpiar_texto(itm), border=1, align="C")
            pdf.cell(65, 6, limpiar_texto(dsc)[:35], border=1) 
            
            if len(det_str) > 85: pdf.set_font("Arial", "", 7.5)
            else: pdf.set_font("Arial", "", 9)   
                
            pdf.cell(140, 6, det_str[:125], border=1) 
            pdf.set_font("Arial", "", 9) 
            
            pdf.cell(15, 6, limpiar_texto(cnt), border=1, align="C")
            pdf.cell(20, 6, limpiar_texto(esp_str), border=1, align="C")
            pdf.cell(20, 6, limpiar_texto(kg_str), border=1, align="C", ln=True)

        if observaciones and str(observaciones).strip() and str(observaciones) != "nan":
            pdf.ln(5)
            pdf.set_font("Arial", "I", 9)
            pdf.multi_cell(0, 6, limpiar_texto(f"Comentarios / Observaciones: {observaciones}"), border=1)

        # ==========================================================
        # --- MATRIZ ESTRUCTURADA: CONTROL DE PRODUCCIÓN EN TALLER ---
        # ==========================================================
        if es_final:
            pdf.ln(12)
            y_actual = pdf.get_y()
            
            # Control de salto de página de seguridad
            if y_actual > 145:
                pdf.add_page()
                y_actual = 20
            
            # 1. Barra de Título Superior (Alineada al ancho total de la tabla: 275mm)
            pdf.set_xy(10, y_actual)
            pdf.set_font("Arial", "B", 10)
            # Dibujamos fondo gris claro sutil simulando tu captura
            pdf.set_fill_color(240, 240, 240)
            pdf.cell(275, 7, limpiar_texto("CONTROL DE PRODUCCIÓN EN TALLER"), border=1, ln=True, align="C", fill=True)
            
            # 2. Dibujar Marcos de los dos Casilleros de Control (Alto: 40mm cada uno)
            alto_cuadro = 40
            pdf.rect(10, y_actual + 7, 137.5, alto_cuadro)     # Casillero Izquierdo (Firma)
            pdf.rect(147.5, y_actual + 7, 137.5, alto_cuadro)  # Casillero Derecho (Timbre)
            
            # --- CASILLERO IZQUIERDO: FIRMA JEFE DE FABRICACIÓN ---
            pdf.set_xy(10, y_actual + 9)
            pdf.set_font("Arial", "B", 9)
            pdf.cell(137.5, 5, limpiar_texto("Firma Jefe Fabricación Termofrio:"), align="C", ln=True)
            
            # Inyección de Firma (Flotando centrada en su cuadro)
            try:
                if firma_seguro:
                    pdf.image(firma_seguro, x=56, y=y_actual + 13, w=45) 
            except Exception:
                pass
                
            # Línea de firma formal al fondo del cuadro izquierdo
            pdf.line(30, y_actual + 41, 127, y_actual + 41)
            
            # --- CASILLERO DERECHO: TIMBRE REVISIÓN / CALIDAD ---
            pdf.set_xy(147.5, y_actual + 9)
            pdf.set_font("Arial", "B", 9)
            pdf.cell(137.5, 5, limpiar_texto("Revisado por (Control de Calidad):"), align="C", ln=True)
            
            # Inyección del Timbre (Centrado en su cuadro de revisión)
            try:
                if timbre_seguro:
                    pdf.image(timbre_seguro, x=201, y=y_actual + 13, w=30)
            except Exception:
                pass
                
            # Línea de revisión formal al fondo del cuadro derecho
            pdf.line(167, y_actual + 41, 265, y_actual + 41)

        pdf.output(ruta_pdf)
        return ruta_pdf
    except Exception as e:
        print(f"Error general PDF: {e}")
        return None

def generar_pdf_firmado(ticket_id, kg_reales=0):
    conn = get_connection()
    try:
        ped = pd.read_sql(f"SELECT * FROM pedidos WHERE num_pedido = '{ticket_id}'", conn)
        if ped.empty: return None
        items = pd.read_sql(f"SELECT * FROM items_pedido WHERE pedido_id = {ped.iloc[0]['id']}", conn)
        return generar_pdf_cliente(
            pedido_num=ticket_id, tf=ped.iloc[0]['tf'], obra=ped.iloc[0]['obra_codigo'],
            ceco=ped.iloc[0]['ceco'], solicitante=ped.iloc[0]['quien_envia'], items_df=items,
            kg_est=ped.iloc[0]['kg_estimados'], observaciones=ped.iloc[0]['observaciones'],
            men=ped.iloc[0]['men'], 
            es_final=True
        )
    finally:
        conn.close()

# --- SEGURIDAD ---
if 'logged_in' not in st.session_state or not st.session_state.logged_in:
    st.warning("⚠️ Acceso Restringido. Por favor inicie sesión en la pantalla Principal.")
    st.stop()

if st.session_state.get('rol') == 'cliente':
    st.error("🔒 Acceso denegado. Este portal es de uso exclusivo para administración de taller.")
    st.stop()


# --- LISTAS Y MAPEOS ---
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

LISTA_SIMETRIAS = [
    "Asimétrica", "Inferior Parejo", "Pareja Der. - Inf. Pareja",
    "Pareja Der. - Simétrica", "Pareja Der. - Sup. Pareja",
    "Pareja Izq. - Inf. Pareja", "Pareja Izq. - Simétrica",
    "Pareja Izq. - Sup. Pareja", "Simétrica - Inf. Pareja",
    "Simétrica - Simétrica", "Simétrica - Sup. Pareja",
    "Simétrico", "Superior Parejo", "Cuadrado"
]

LISTA_UNIONES = [
    "Balleta", "Copla Rodón", "Embutido", "Escu. - Recar. 25", "Escuadra",
    "Flange", "Liso", "Malla", "Pestaña 15", "Pestaña 25", "Pestaña 30",
    "Pestaña 40", "Pestaña 50", "TDF", "Triple 50", "Triple 60",
    "Tapa ciega", "Tapa c/collarin"
]

MAPEO_CAMPOS = {
    "Ducto Recto": ["A", "B", "H", "Entrada", "Salida"],
    "Codo": ["A", "B", "Simetria", "Angulo", "Entrada", "Salida"],
    "Codo Transfor.": ["A", "B", "Simetria", "C", "D", "Angulo", "Entrada", "Salida"],
    "Medio Codo": ["A", "B", "Simetria", "Angulo", "Entrada", "Salida"],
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
    "Pieza especial": ["A", "B", "d", "Simetria", "C", "D", "H", "Dia1", "Dia2", "Angulo", "Casquetes", "Entrada", "Salida"]
}

def obtener_siguiente_correlativo_obra(obra_codigo, tf):
    conn = get_connection()
    c = conn.cursor()
    obra_segura = obra_codigo if (obra_codigo and str(obra_codigo).strip() != "" and obra_codigo != "Seleccione Obra...") else "NULO_OBRA_XYZ"
    tf_seguro = tf if (tf and str(tf).strip() != "") else "NULO_TF_XYZ"
    
    c.execute("SELECT num_pedido FROM pedidos WHERE obra_codigo = %s OR tf = %s ORDER BY id DESC LIMIT 1", (obra_segura, tf_seguro))
    resultado = c.fetchone()
    conn.close()

    if resultado and resultado[0]:
        ultimo_num_texto = str(resultado[0])
        try:
            if "-" in ultimo_num_texto: ultimo_numero = int(ultimo_num_texto.split('-')[-1])
            else: ultimo_numero = int(ultimo_num_texto)
            nuevo_numero = ultimo_numero + 1
        except ValueError: nuevo_numero = 1
    else: nuevo_numero = 1
        
    return f"OT-{nuevo_numero}"

def actualizar_bd_estructuras():
    conn = get_connection(); c = conn.cursor()
    try: c.execute("ALTER TABLE pedidos ADD COLUMN nivel_urgencia TEXT DEFAULT 'Normal'")
    except: pass 
    try: c.execute("ALTER TABLE pedidos ADD COLUMN ruta_excel TEXT")
    except: pass
    try: c.execute("ALTER TABLE pedidos ADD COLUMN observaciones TEXT DEFAULT ''") 
    except: pass
    try: c.execute("ALTER TABLE pedidos ADD COLUMN men TEXT DEFAULT ''") 
    except: pass
    try: c.execute("ALTER TABLE pedidos ADD COLUMN estado_despacho TEXT DEFAULT 'En Taller'") 
    except: pass
    try: c.execute("ALTER TABLE pedidos ADD COLUMN fecha_despacho DATE") 
    except: pass
    try: c.execute("ALTER TABLE items_pedido ADD COLUMN detalles TEXT")
    except: pass
    try: c.execute('''CREATE TABLE IF NOT EXISTS directorio_solicitantes (id SERIAL PRIMARY KEY, nombre TEXT UNIQUE, correo TEXT)''')
    except: pass
    try: c.execute('''CREATE TABLE IF NOT EXISTS maestro_obras (tf TEXT, ceco TEXT, nombre TEXT)''')
    except: pass
    for col in ['kg_contrato', 'kg_adicionales', 'kg_historicos', 'kg_hist_galv', 'kg_hist_fe', 'kg_hist_inox']:
        try: c.execute(f"ALTER TABLE maestro_obras ADD COLUMN {col} REAL DEFAULT 0.0")
        except: pass
    conn.commit(); conn.close()

actualizar_bd_estructuras() 

def get_precios_df():
    conn = get_connection()
    try: df = pd.read_sql("SELECT * FROM lista_precios", conn)
    except: df = pd.DataFrame()
    conn.close()
    return df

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

def get_materiales_disponibles():
    conn = get_connection()
    try:
        df = pd.read_sql("SELECT DISTINCT material FROM lista_precios WHERE material != 'Pieza Especial'", conn)
        materiales = df['material'].dropna().unique().tolist()
    except: materiales = []
    conn.close()
    if "Galvanizado" not in materiales: materiales.insert(0, "Galvanizado")
    return sorted(materiales)

def buscar_precio_logica_v39(desc, cant, peso, df_precios, material_seleccionado):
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
    except Exception as e:
        return 0.0

def calcular_semaforo(row):
    if row['estado'] == 'Terminado': return "✅ Finalizado"
    try:
        limite = pd.to_datetime(row['fecha_limite'], format='mixed', errors='coerce').date()
        hoy = datetime.now().date()
        dias = (limite - hoy).days
        if dias < 0: return "🔴 VENCIDO"
        elif dias <= 2: return "🟡 Por Vencer"
        else: return "🟢 En Plazo"
    except: return "⚪ Error"

def procesar_pedido(archivo, df_precios, material_default):
    xls = pd.ExcelFile(archivo)
    enc = {"obra":"", "num":"", "envia":"", "fecha":None, "m2": 0.0, "tf": ""}
    items = []
    hoja_items = None
    for h in xls.sheet_names:
        if "HOJA DE PEDIDO" in h.upper(): hoja_items = h; break
    if not hoja_items:
        for h in xls.sheet_names:
            if "DISEÑO" in h.upper() or "DISENO" in h.upper(): hoja_items = h; break
    if not hoja_items and xls.sheet_names: hoja_items = xls.sheet_names[0]
    
    for h in xls.sheet_names:
        if "DISEÑO" in h.upper() or "DISENO" in h.upper():
            try:
                df_temp = pd.read_excel(xls, sheet_name=h, header=None)
                tf_c = df_temp.iloc[5, 3] 
                if not pd.isna(tf_c): enc["tf"] = str(tf_c).replace(".0", "").strip()
            except: pass; break
            
    if hoja_items:
        try:
            df = pd.read_excel(xls, sheet_name=hoja_items, header=None)
            if not enc["tf"]:
                try: enc["tf"] = str(df.iloc[5, 3]).replace(".0", "").strip()
                except: pass
            try:
                enc["obra"] = str(df.iloc[5, 6]); enc["num"] = str(df.iloc[6, 6]); enc["envia"] = str(df.iloc[7, 6]) 
                enc["m2"] = pd.to_numeric(df.iloc[7, 34], errors='coerce') or 0.0
            except: pass
            
            row_h = -1; col_d = 8; col_c = 10; col_p = 32; col_esp = 30 
            for r in range(20):
                for c in range(df.shape[1]):
                    v = str(df.iloc[r, c]).upper()
                    if "DESCRIPCI" in v: row_h = r; col_d = c
                    if "CANT" in v and "." in v: col_c = c
                    if "KILOS" in v: col_p = c
                    if "ESP" in v or "MM" in v: col_esp = c
                if row_h != -1: break
            if row_h == -1: row_h = 10 
            
            for r in range(row_h+1, len(df)):
                desc = str(df.iloc[r, col_d]).strip()
                if desc == "nan" or desc == "" or "TOTAL" in desc.upper(): continue
                inum = df.iloc[r, 0] if not pd.isna(df.iloc[r, 0]) else df.iloc[r, 2]
                cnt = pd.to_numeric(df.iloc[r, col_c], errors='coerce') or 0.0
                pes = pd.to_numeric(df.iloc[r, col_p], errors='coerce') or 0.0
                esp = pd.to_numeric(df.iloc[r, col_esp], errors='coerce') or 0.0
                if cnt == 0 and pes == 0: continue
                pu, tot, un, ori = buscar_precio_logica_v39(desc, cnt, pes, df_precios, material_default)
                items.append({"item_num":inum, "descripcion":desc, "cantidad":cnt, "espesor":esp, "peso_total":pes, "material": material_default, "unidad_cobro":un, "precio_unitario":pu, "total_linea":tot, "origen_precio":ori})
        except: pass
    
    df_result = pd.DataFrame(items)
    return enc, df_result
import math
from typing import List, Dict, Any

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

def calcular_materiales_montaje(
    items_pedido: List[Dict[str, Any]], 
    l_tramo_recto_cm: float = 120.0,
    espaciado_soporte_m: float = 2.5
) -> Dict[str, Any]:
    total_piezas = 0
    total_bocas_tdf = 0
    longitud_total_rectos_m = 0.0
    accesorios_pesados = 0
    perimetro_acumulado_cm = 0.0
    grapas_totales = 0

    for item in items_pedido:
        tipo = str(item.get('tipo', '')).upper().strip()
        cant = int(item.get('cantidad', 1))
        ancho = float(item.get('ancho_cm', 0.0))
        alto = float(item.get('alto_cm', 0.0))
        largo = float(item.get('largo_cm', 0.0))
        
        perimetro_boca_cm = 2.0 * (ancho + alto)
        
        if 'RECT' in tipo:
            tramos = math.ceil(largo / l_tramo_recto_cm) if largo > 0 else 1
            piezas_reales = tramos * cant
            total_piezas += piezas_reales
            total_bocas_tdf += piezas_reales * 2
            longitud_total_rectos_m += (largo / 100.0) * cant
            bocas_item = piezas_reales * 2
            perimetro_acumulado_cm += perimetro_boca_cm * piezas_reales
        elif any(k in tipo for k in ['PANTALON', 'BIFURCACION', 'DERIVACION', 'TE']):
            total_piezas += cant
            total_bocas_tdf += cant * 3
            accesorios_pesados += cant
            bocas_item = cant * 3
            perimetro_acumulado_cm += perimetro_boca_cm * cant
        elif 'TAPA' in tipo:
            total_piezas += cant
            total_bocas_tdf += cant * 1
            bocas_item = cant * 1
            perimetro_acumulado_cm += perimetro_boca_cm * cant
        else:
            total_piezas += cant
            total_bocas_tdf += cant * 2
            accesorios_pesados += cant
            bocas_item = cant * 2
            perimetro_acumulado_cm += perimetro_boca_cm * cant

        def clips_por_lado(lado_cm: float) -> int:
            if lado_cm <= 40.0:
                return 1
            elif lado_cm <= 80.0:
                return 2
            else:
                return math.ceil(lado_cm / 30.0)
        
        grapas_por_boca = 2 * (clips_por_lado(ancho) + clips_por_lado(alto))
        grapas_totales += grapas_por_boca * (bocas_item // 2)

    juntas_estimadas = max(1, total_piezas - 1) if total_piezas > 1 else 1
    esquineros_totales = juntas_estimadas * 8
    pernos_totales = juntas_estimadas * 4
    
    if total_piezas > 0 and perimetro_acumulado_cm > 0:
        perimetro_promedio_m = (perimetro_acumulado_cm / total_piezas) / 100.0
    else:
        perimetro_promedio_m = 1.6
    
    metros_gasket = round(juntas_estimadas * perimetro_promedio_m * 1.10, 1)

    tramos_soporte_rectos = math.ceil(longitud_total_rectos_m / espaciado_soporte_m)
    trapecios_totales = max(2, tramos_soporte_rectos + accesorios_pesados)

    tacos_losa = trapecios_totales * 2
    varillas_roscadas_m = trapecios_totales * 2
    tuercas_golillas = trapecios_totales * 4

    return {
        "resumen_linea": {
            "total_piezas": total_piezas,
            "juntas_estimadas": juntas_estimadas,
            "bocas_tdf": total_bocas_tdf,
            "longitud_rectos_m": round(longitud_total_rectos_m, 2),
            "trapecios_soporte": trapecios_totales
        },
        "materiales": [
            {"item": "Esquineros / Tacos TDF", "cantidad": esquineros_totales, "unidad": "un", "especificacion": "Acero galvanizado estándar T-25b (8 por junta)"},
            {"item": "Pernos Coche 3/8\" x 1\" c/tuerca", "cantidad": pernos_totales, "unidad": "un", "especificacion": "Grado 2 galvanizado (4 por junta de esquinas)"},
            {"item": "Grapas / Clips TDF (Cleats)", "cantidad": max(grapas_totales, juntas_estimadas * 4), "unidad": "un", "especificacion": "L=150 mm (según peralte y ancho SMACNA)"},
            {"item": "Burlete de Goma", "cantidad": metros_gasket, "unidad": "m", "especificacion": "Espuma celda cerrada / Butilo 3/16\" x 1/2\""},
            {"item": "Tacos de Expansión (Drop-in 3/8\")", "cantidad": tacos_losa, "unidad": "un", "especificacion": "Fijación a losa de hormigón para trapecio"},
            {"item": "Esparrago 3/8\"", "cantidad": varillas_roscadas_m, "unidad": "un (tiras 1m)", "especificacion": "ASTM A36 galvanizada (2 por soporte trapecio)"},
            {"item": "Tuercas y Golillas 3/8\"", "cantidad": tuercas_golillas, "unidad": "juegos", "especificacion": "Nivelación y fijación trapecios"}
        ]
    }




# --- INTERFAZ PRINCIPAL ---
st.title("📦 Producción - Termofrio SPA")
tab1, tab2, tab3, tab4, tab5 = st.tabs(["📥 Ingreso", "📋 Gestión & Cierre", "⚙️ Configuración", "📊 Informes EDP", "📈 Dashboard"])

with tab1:
    st.header("Gestión de Nuevos Pedidos")
    t_excel, t_manual = st.tabs(["📁 Carga Rápida por Excel", "✍️ Ingreso Manual de Piezas"])
    
    with t_excel:
        mats_db = get_materiales_disponibles()
        material_sel = st.selectbox("🛠️ Material del Pedido (Excel)", mats_db, key="mat_excel_admin")
        arch_ped = st.file_uploader("Sube Excel Pedido", type=["xls", "xlsx", "xlsm"])
        
        if arch_ped:
            enc, df_det = procesar_pedido(arch_ped, get_precios_df(), material_sel)
            if df_det.empty: 
                st.error("❌ Sin items válidos detectados.")
            else:
                ceco_bd, obra_bd = buscar_datos_por_tf(enc['tf'])
                c1, c2, c3, c4 = st.columns(4)
                with c1: st.text_input("TF Detectado", value=enc['tf'], disabled=True)
                with c2: obra_input = st.text_input("Obra Oficial", value=obra_bd if obra_bd else enc['obra'])
                with c3: ceco_input = st.text_input("CECO Oficial", value=ceco_bd if ceco_bd else "")
                with c4: m2_input = st.number_input("M2 Totales", value=enc['m2'], format="%.2f")
                
                c5, c6 = st.columns(2)
                with c5: quien = st.text_input("Solicitante", value=enc['envia'])
                with c6: fuente = st.text_input("Fuente / Etiqueta", value="Carga Masiva")
                
                edited_df = st.data_editor(df_det, use_container_width=True, num_rows="dynamic")
                neto = edited_df['total_linea'].sum(); peso = edited_df['peso_total'].sum()
                st.markdown(f"### 💰 Neto: $ {neto:,.0f} | ⚖️ Peso: {peso:,.1f} Kg")
                
                if st.button("📥 Guardar Pedido (Excel)", type="primary", key="btn_guardar_excel_definitivo"):
                    
                    # 🔥 REEMPLAZO CLAVE: Usamos la función maestra en Python para evitar el InvalidTextRepresentation de Postgres
                    numero_oficial = obtener_siguiente_correlativo_obra(str(obra_input).strip(), enc['tf'])
                    
                    fecha_str = datetime.now().strftime("%Y%m%d_%H%M%S")
                    # Usamos el numero_oficial directamente para el nombre del archivo
                    ruta_guardado = os.path.join(CARPETA_EXCELS, f"Pedido_Local_{numero_oficial}_{fecha_str}.xlsx")
                    
                    with open(ruta_guardado, "wb") as f:
                        f.write(arch_ped.getvalue())
                        
                    flim = pd.Timestamp(datetime.now()) + BusinessDay(5)
                    
                    conn = get_connection(); c = conn.cursor()
                    
                    query_ped = """INSERT INTO pedidos 
                    (num_pedido, tf, obra_codigo, ceco, quien_envia, fuente, fecha_recepcion, fecha_limite, total_neto_estimado, kg_estimados, kg_reales, m2_totales, estado, estado_plazo, nivel_urgencia, ruta_excel, observaciones, men) 
                    VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s) RETURNING id"""
                    
                    c.execute(query_ped, (
                        numero_oficial, enc['tf'], str(obra_input).strip(), str(ceco_input).strip(), 
                        quien, fuente, datetime.now(), flim.date(), float(neto), float(peso), 
                        0.0, float(m2_input), 'Pendiente', 'En Proceso', 'Normal', ruta_guardado, "", ""
                    ))
                    
                    # 🔑 CORRECCIÓN: Rescatamos el ID con doble seguro (Postgres Nativo + Adaptador)
                    resultado = c.fetchone()
                    if resultado is not None:
                        pid = resultado[0]
                    else:
                        pid = c.lastrowid  # El adaptador guardó el ID en secreto aquí
                    
                    # 🚀 TRUCO: Buscamos el ID más alto ANTES de guardar los ítems del Excel
                    c.execute("SELECT COALESCE(MAX(id), 0) FROM items_pedido")
                    ultimo_id_item = int(c.fetchone()[0])
                    
                    query_item = """INSERT INTO items_pedido 
                    (id, pedido_id, item_numero, descripcion, detalles, cantidad, peso_total, espesor, material, unidad_cobro, precio_unitario, total_linea, origen_precio) 
                    VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)"""
                    
                    for _, r in edited_df.iterrows():
                        ultimo_id_item += 1  # 🚀 Sumamos 1 al ID en cada pieza nueva
                        
                        c.execute(query_item, (
                            ultimo_id_item, # <-- Inyectamos el ID generado aquí
                            pid, str(r['item_num']).strip(), str(r['descripcion']).strip(), "", int(r['cantidad']),
                            float(r['peso_total']), float(r['espesor']), str(r['material']).strip(), str(r['unidad_cobro']).strip(),
                            float(r['precio_unitario']), float(r['total_linea']), str(r['origen_precio']).strip()
                        ))
                        
                    conn.commit()
                    conn.close()
                    st.success(f"¡Pedido guardado exitosamente como la orden N° {numero_oficial}!")
                    st.rerun()

with t_manual:
        if 'carrito_admin' not in st.session_state:
            st.session_state.carrito_admin = []

        st.info("Formulario Inteligente: Selecciona la pieza y el sistema solo te pedirá las dimensiones necesarias.")
        
        df_obras_m = get_obras_ceco_df()
        lista_obras = ["Seleccione Obra..."] + df_obras_m['nombre'].tolist() if not df_obras_m.empty else ["Seleccione Obra..."]
        
        col_m1, col_m2, col_m3 = st.columns(3)
        with col_m1:
            tf_manual = st.text_input("Código TF ó CC (Ej: 13655 o CC02)")
            ceco_auto, obra_auto = buscar_datos_por_tf(tf_manual)
            index_obra = 0
            if obra_auto and obra_auto in lista_obras: index_obra = lista_obras.index(obra_auto)
            obra_manual = st.selectbox("🏗️ Obra Destino", lista_obras + ["Otra (Escribir manual)"], index=index_obra)
            if obra_manual == "Otra (Escribir manual)": obra_manual = st.text_input("Escribir nombre de la obra:", value=obra_auto if obra_auto else "")

        with col_m2:
            num_manual = st.text_input("N° de Pedido (Automático)", value="Se asignará automáticamente", disabled=True)
            
            default_ceco_admin = ceco_auto if ceco_auto else ""
            if tf_manual.strip().upper() == "CC02":
                default_ceco_admin = "4-02-002 EXTRAS"
                
            ceco_manual = st.text_input("CECO (Opcional)", value=default_ceco_admin)
            men_manual = st.text_input("MEN (Opcional)")
            
        with col_m3:
            quien_manual = st.text_input("👤 Solicitante (OBLIGATORIO)")
            correo_manual = st.text_input("📧 Correo Electrónico (OBLIGATORIO)")
            
        col_mat, col_aisl = st.columns([2, 1])
        with col_mat: mat_manual = st.selectbox("🛠️ Material General", get_materiales_disponibles(), key="mat_manual_admin")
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
        
        df_precios_m = get_precios_df()
        
        c_p1, c_p2 = st.columns([3, 1])
        with c_p1:
            opcion_desc = st.selectbox("Nombre de la Pieza", ["Seleccione..."] + LISTA_DESCRIPCIONES + ["Otra (Escribir manual)"])
            desc_m = st.text_input("Escribir nombre de la pieza:") if opcion_desc == "Otra (Escribir manual)" else (opcion_desc if opcion_desc != "Seleccione..." else "")
        cant_m = c_p2.number_input("Cantidad", min_value=1, value=1, key="cant_m")

        l_a = l_b = l_c = l_d = l_d_desv = l_h = diam = diam2 = ang = casq = sim = u_ent = u_sal = ""
        
        if desc_m:
            req_fields = MAPEO_CAMPOS.get(desc_m, MAPEO_CAMPOS.get("Pieza especial", []))
            
            with st.expander("📐 Dimensiones de Fabricación", expanded=True):
                if any(k in req_fields for k in ["A", "B", "C", "D", "d"]):
                    cg1 = st.columns(5)
                    if "A" in req_fields: l_a = cg1[0].text_input("Lado A (cm) *", placeholder="Ej: 50")
                    if "B" in req_fields: l_b = cg1[1].text_input("Lado B (cm) *", placeholder="Ej: 30")
                    
                    lbl_c = "Lado C (cm)" if desc_m == "Pleno" else "Lado C (cm) *"
                    if "C" in req_fields: l_c = cg1[2].text_input(lbl_c, placeholder="Ej: 20")
                    
                    lbl_d = "Lado D (cm)" if desc_m == "Pleno" else "Lado D (cm) *"
                    if "D" in req_fields: l_d = cg1[3].text_input(lbl_d, placeholder="Ej: 20")
                    
                    if "d" in req_fields: l_d_desv = cg1[4].text_input("Desviación d (cm) *", placeholder="Ej: 10")
                
                if any(k in req_fields for k in ["H", "Dia1", "Dia2", "Angulo", "Casquetes"]):
                    cg2 = st.columns(5)
                    
                    if "H" in req_fields: l_h = cg2[0].text_input("Altura/Largo H (cm) *", placeholder="Ej: 150")
                    
                    lbl_dia1 = "Diámetro 1 (cm)" if desc_m in ["Caja Difusora", "Caja Difusora Esp."] else "Diámetro 1 (cm) *"
                    if "Dia1" in req_fields: diam = cg2[1].text_input(lbl_dia1, placeholder="Ej: 25")
                    
                    if "Dia2" in req_fields: diam2 = cg2[2].text_input("Diámetro 2 (cm) *", placeholder="Ej: 15")
                    if "Angulo" in req_fields: ang = cg2[3].text_input("Ángulo (°)", placeholder="Ej: 45")
                    if "Casquetes" in req_fields: casq = cg2[4].text_input("N° Casquetes", placeholder="Ej: 3")
                
                if any(k in req_fields for k in ["Simetria", "Entrada", "Salida"]):
                    cg3 = st.columns(3)
                    if "Simetria" in req_fields: sim = cg3[0].selectbox("Simetría *", [""] + LISTA_SIMETRIAS)
                    if "Entrada" in req_fields: u_ent = cg3[1].selectbox("Unión Entrada *", [""] + LISTA_UNIONES)
                    if "Salida" in req_fields: u_sal = cg3[2].selectbox("Unión Salida *", [""] + LISTA_UNIONES)

            max_dim_cm = 0.0
            for val in [l_a, l_b, l_c, l_d, diam, diam2]:
                if val:
                    try: max_dim_cm = max(max_dim_cm, float(str(val).replace(',', '.')))
                    except: pass
            
            max_mm = max_dim_cm * 10
            esp_smacna = calcular_espesor_por_presion(max_mm, presion_sel)

            cw1, cw2, cw3 = st.columns(3)
            with cw1:
                key_esp = f"esp_dyn_admin_{desc_m}_{esp_smacna}_{presion_sel}"
                esp_m = st.number_input("Espesor (mm)", min_value=0.0, value=float(esp_smacna), step=0.1, key=key_esp)
                st.caption(f"📏 Sugerido para {presion_sel}: **{esp_smacna} mm**")
                
            with cw2:
                peso_teorico = calcular_peso_teorico(desc_m, l_a, l_b, l_c, l_d, l_h, diam, diam2, esp_m)
                
                if peso_teorico > 0:
                    peso_mostrar = peso_teorico * cant_m
                    lbl_ayuda = f"🧮 Cálculo Teórico"
                else:
                    conn_h = get_connection(); c_h = conn_h.cursor()
                    c_h.execute("SELECT peso_total, cantidad FROM items_pedido WHERE upper(descripcion)=%s AND cantidad>0 AND peso_total>0", (desc_m.upper().strip(),))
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
                        "Entrada": "Unión Entrada", "Salida": "Unión Salida"
                    }
                    
                    campos_llenos = {
                        "A": l_a, "B": l_b, "C": l_c, "D": l_d, "d": l_d_desv,
                        "H": l_h, "Dia1": diam, "Dia2": diam2, "Angulo": ang,
                        "Casquetes": casq, "Simetria": sim, "Entrada": u_ent, "Salida": u_sal
                    }
                    
                    faltan = []
                    if opcion_desc not in ["Pieza especial", "Otra (Escribir manual)", "Seleccione..."]:
                        for req in req_fields:
                            if desc_m == "Pleno" and req in ["C", "D"]: continue 
                            if desc_m in ["Caja Difusora", "Caja Difusora Esp."] and req == "Dia1": continue 
                            if not str(campos_llenos.get(req, "")).strip():
                                faltan.append(NOMBRES_CAMPOS.get(req, req))
                    
                    if not desc_m.strip():
                        st.error("❌ Debes escribir o seleccionar el nombre de la pieza.")
                    elif faltan:
                        st.error(f"❌ No puedes agregar esta pieza. Faltan datos obligatorios para '{desc_m}': **{', '.join(faltan)}**")
                    else:
                        pu, tot, un, ori = buscar_precio_logica_v39(desc_m, cant_m, peso_m, df_precios_m, mat_manual)
                        
                        dims_str = []
                        if l_a: dims_str.append(f"A:{l_a}cm")
                        if l_b: dims_str.append(f"B:{l_b}cm")
                        if l_c: dims_str.append(f"C:{l_c}cm")
                        if l_d: dims_str.append(f"D:{l_d}cm")
                        if l_d_desv: dims_str.append(f"d:{l_d_desv}cm")
                        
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

                        st.session_state.carrito_admin.append({
                            "item_num": len(st.session_state.carrito_admin) + 1,
                            "Descripción": desc_m.strip(),
                            "Cantidad": cant_m,
                            "Espesor": esp_m,
                            "Kg": peso_m,
                            "Detalles/Medidas": texto_final_medidas,
                            "material": mat_manual,
                            "unidad_cobro": un,
                            "precio_unitario": pu,
                            "total_linea": tot,
                            "origen_precio": ori,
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
        st.markdown("#### 📋 2. Resumen del Pedido Manual")
        
        if len(st.session_state.carrito_admin) > 0:
            df_carrito = pd.DataFrame(st.session_state.carrito_admin)
            
            st.dataframe(
                df_carrito[['item_num', 'Descripción', 'Detalles/Medidas', 'Cantidad', 'Espesor', 'Kg']], 
                column_config={"item_num": "Ítem N°"},
                use_container_width=True, hide_index=True
            )

            col_b1, col_b2 = st.columns([1, 4])
            with col_b1:
                if st.button("🗑️ Borrar Última Pieza"):
                    st.session_state.carrito_admin.pop()
                    st.rerun()

            peso_total_carrito = df_carrito['Kg'].sum()
            neto_total_carrito = df_carrito['total_linea'].sum()
            st.markdown(f"### ⚖️ Peso Estimado Total: {peso_total_carrito:,.2f} Kg")

            # --- NUEVO: CÁLCULO DE MATERIALES DE MONTAJE SMACNA ---
            resultado_montaje = calcular_materiales_montaje(st.session_state.carrito_admin)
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
                for idx, item in enumerate(st.session_state.carrito_admin, start=1):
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
            comentarios_manual = st.text_area("Comentarios u Observaciones del Pedido", placeholder="Ej: Entregar por acceso lateral...", key="obs_admin_bottom")

            if st.button("🚀 Confirmar y Guardar Pedido Manual", type="primary"):
                if obra_manual == "Seleccione Obra..." or not quien_manual.strip() or not correo_manual.strip():
                    st.error("❌ Falta información: Obra, Solicitante y Correo son campos obligatorios.")
                else:
                    try:
                        # 1. Lógica del Solicitante (Plana, fuera del resto del código)
                        conn = get_connection()
                        c = conn.cursor()
                        
                        c.execute("SELECT id FROM directorio_solicitantes WHERE nombre = %s", (quien_manual.strip(),))
                        resultado = c.fetchone()

                        if resultado:
                            c.execute("UPDATE directorio_solicitantes SET correo = %s WHERE nombre = %s", 
                                      (correo_manual.strip(), quien_manual.strip()))
                        else:
                            c.execute("INSERT INTO directorio_solicitantes (nombre, correo) VALUES (%s, %s)", 
                                      (quien_manual.strip(), correo_manual.strip()))

                        # 2. Ahora que el solicitante está listo, guardamos el pedido (SIEMPRE)
                        numero_oficial = obtener_siguiente_correlativo_obra(obra_manual, tf_manual)
                        
                        fuente_guardado = "Generado Manualmente Taller"
                        if aislacion_manual: fuente_guardado += " (Aislación)"
                        if forro_metalico_manual: fuente_guardado += " (Forro Metálico)"
                        
                        try:
                            from pandas.tseries.offsets import BusinessDay
                            flim = pd.Timestamp(datetime.now()) + BusinessDay(5)
                            fecha_limite_final = flim.date()
                        except:
                            from datetime import timedelta
                            fecha_limite_final = (datetime.now() + timedelta(days=7)).date()

                        query_insert_pedido_manual = """
                        INSERT INTO pedidos 
                        (num_pedido, tf, obra_codigo, ceco, quien_envia, fuente, fecha_recepcion, fecha_limite, total_neto_estimado, kg_estimados, kg_reales, m2_totales, estado, estado_plazo) 
                        VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s) 
                        """
                        
                        c.execute(query_insert_pedido_manual, (
                            str(numero_oficial), tf_manual, obra_manual, ceco_manual, quien_manual, fuente_guardado, 
                            datetime.now(), fecha_limite_final, float(neto_total_carrito), float(peso_total_carrito), 
                            0.0, 0.0, 'Pendiente', 'En Proceso'
                        ))
                        
                        pid = c.lastrowid # ID del pedido creado

                        # 3. Guardar Ítems (Con Contador Dinámico)
                        # Buscamos el ID más alto ANTES de entrar al ciclo
                        c.execute("SELECT COALESCE(MAX(id), 0) FROM items_pedido")
                        ultimo_id_item = int(c.fetchone()[0])
                        
                        # Agregamos la columna 'id' al principio y un '%s' extra
                        query_insert_item_manual = """
                        INSERT INTO items_pedido 
                        (id, pedido_id, item_numero, descripcion, cantidad, peso_total, espesor, material, unidad_cobro, precio_unitario, total_linea, origen_precio, detalles)
                        VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                        """

                        for r in st.session_state.carrito_admin:
                            ultimo_id_item += 1  # 🚀 EL TRUCO: Sumamos 1 al ID en cada vuelta del ciclo
                            
                            detalles_manuales = str(r.get('Detalles/Medidas', r.get('detalles', ''))).strip()
                            if detalles_manuales in ['None', 'nan', '']: detalles_manuales = ""
                            
                            # 🔥 Ejecutamos inyectando el ID generado como primer parámetro
                            c.execute(query_insert_item_manual, (
                                ultimo_id_item, 
                                pid,
                                str(r['item_num']),
                                str(r['Descripción']),
                                int(r['Cantidad']),
                                float(r['Kg']),
                                float(r['Espesor']),
                                str(r['material']),
                                str(r['unidad_cobro']),
                                float(r['precio_unitario']),
                                float(r['total_linea']),
                                str(r['origen_precio']),
                                detalles_manuales
                            ))

                        conn.commit()
                        conn.close()
                        
                        st.session_state.carrito_admin = []
                        st.success(f"📥 ¡Pedido manual creado como {numero_oficial}!")
                        st.rerun()
                        
                    except Exception as e:
                        st.error(f"❌ Error al guardar: {e}")

# ==========================================================
# --- PESTAÑA 2: GESTIÓN DE PEDIDOS Y URGENCIAS ---
# ==========================================================
with tab2:
    st.header("📋 Gestión de Pedidos y Urgencias")
    conn = get_connection()
    dfp = pd.read_sql("SELECT * FROM pedidos ORDER BY id DESC", conn)
    conn.close()

    if not dfp.empty:
        dfp['Alerta'] = dfp.apply(calcular_semaforo, axis=1)
        
        filtro = st.radio("Ver registros de Base de Datos:", ["Pendientes", "Terminados", "Todos"], horizontal=True)

        if filtro == "Pendientes": dfv = dfp[dfp['estado']=='Pendiente']
        elif filtro == "Terminados": dfv = dfp[dfp['estado']=='Terminado']
        else: dfv = dfp
        
        cols_view = ['Alerta', 'num_pedido', 'tf', 'obra_codigo', 'quien_envia', 'nivel_urgencia', 'fecha_recepcion', 'fecha_limite', 'kg_estimados', 'kg_reales', 'estado']
        columnas_finales = [c for c in cols_view if c in dfv.columns]
        #st.dataframe(dfv[columnas_finales], use_container_width=True, hide_index=True)

        mapa_materiales = {}
    if not dfv.empty and 'id' in dfv.columns:
            try:
                ids_tabla = dfv['id'].dropna().unique().tolist()
                if ids_tabla:
                    conn_m = get_connection()
                    es_pg = "psycopg" in str(type(conn_m)).lower()
                    ph = ",".join(["%s"] * len(ids_tabla)) if es_pg else ",".join(["?"] * len(ids_tabla))
                    df_m = pd.read_sql(
                        f"SELECT pedido_id, material FROM items_pedido WHERE pedido_id IN ({ph})",
                        conn_m,
                        params=ids_tabla
                    )
                    conn_m.close()

                    if not df_m.empty and 'material' in df_m.columns:
                        df_m['material'] = df_m['material'].fillna('').astype(str).str.strip()
                        df_m = df_m[df_m['material'] != '']
                        mapa_materiales = (
                            df_m.groupby('pedido_id')['material']
                            .apply(lambda s: ", ".join(dict.fromkeys(s)))
                            .to_dict()
                        )
            except Exception:
                mapa_materiales = {}

                dfv = dfv.copy()
            if 'id' in dfv.columns:
                dfv['material'] = dfv['id'].map(mapa_materiales).fillna("Sin Especificar")
            else:
                dfv['material'] = "Sin Especificar"

            cols_view = [
                'Alerta', 'num_pedido', 'tf', 'obra_codigo', 'material',
                'quien_envia', 'nivel_urgencia', 'fecha_recepcion', 'fecha_limite',
                'kg_estimados', 'kg_reales', 'estado'
    ]
    columnas_finales = [c for c in cols_view if c in dfv.columns]
    st.dataframe(dfv[columnas_finales], use_container_width=True, hide_index=True)

        # --- LEYENDA DE KG ESTIMADOS Y PENDIENTES POR MATERIAL ---
    if not dfv.empty:
        kg_est_col = pd.to_numeric(dfv['kg_estimados'], errors='coerce').fillna(0.0)
        kg_real_col = pd.to_numeric(dfv['kg_reales'], errors='coerce').fillna(0.0)
        mask_pend = dfv['estado'].astype(str).str.strip().str.lower() == 'pendiente'

        total_kg_estimados = kg_est_col.sum()
        kg_pendientes_compra = (kg_est_col[mask_pend] - kg_real_col[mask_pend]).clip(lower=0).sum()
        cant_pendientes = int(mask_pend.sum())

        st.info(
                f"📊 **Resumen General (tabla actual):** "
                f"**Total Kg Estimados:** {total_kg_estimados:,.1f} Kg  |  "
                f"**Kg Pendientes por Fabricar:** {kg_pendientes_compra:,.1f} Kg ({cant_pendientes} OTs pendientes)"
            )

        # Desglose por tipo de material en las OTs pendientes
        ids_pend = dfv.loc[mask_pend, 'id'].dropna().tolist() if 'id' in dfv.columns else []
        if ids_pend:
            try:
                conn_mat = get_connection()
                placeholders = ",".join(["%s"] * len(ids_pend)) if hasattr(conn_mat, "cursor") and "psycopg" in str(type(conn_mat)).lower() else ",".join(["?"] * len(ids_pend))
                df_mat = pd.read_sql(
                    f"SELECT pedido_id, material, peso_total FROM items_pedido WHERE pedido_id IN ({placeholders})",
                    conn_mat,
                    params=ids_pend
                )
                conn_mat.close()

                if not df_mat.empty:
                    df_mat['material'] = df_mat['material'].fillna('Sin Especificar').astype(str).str.strip()
                    df_mat['peso_total'] = pd.to_numeric(df_mat['peso_total'], errors='coerce').fillna(0.0)
                    res_mat = df_mat.groupby('material', as_index=False)['peso_total'].sum().sort_values('peso_total', ascending=False)

                    partes_mat = [f"**{row['material']}:** {row['peso_total']:,.1f} Kg" for _, row in res_mat.iterrows()]
                    st.caption("🧱 **Pendiente por Material (en OTs pendientes):** " + "  •  ".join(partes_mat))
            except Exception:
                pass

        # =========================================================
        # 🛠️ NUEVO: PANEL PARA EDITAR PIEZAS/ESPECIFICACIONES
        # =========================================================
        with st.expander("🛠️ ¿Te equivocaste en las medidas o cantidades? Editar piezas del pedido"):
            # Usamos la misma lista desplegable de pedidos
            # Generamos la lista de pedidos combinando la OT y la Obra
            opciones_editar = dfp['num_pedido'].astype(str) + " / " + dfp['obra_codigo'].astype(str)
            pedido_sel_piezas = st.selectbox("Selecciona el pedido para editar sus piezas:", opciones_editar, key="sel_editar_piezas")
            
            if pedido_sel_piezas:
                num_ped_piezas = pedido_sel_piezas.split(" / ")[0].strip()
                
                # 1. Necesitamos el ID interno del pedido para buscar sus piezas
                # Como tu dataframe dfp ya tiene la columna 'id', lo sacamos de ahí
                id_pedido_interno = int(dfp[dfp['num_pedido'] == num_ped_piezas].iloc[0]['id'])
                
                # 2. Vamos a la base de datos a buscar SOLO las piezas de este pedido
                try:
                    conn_piezas = get_connection()
                    # Seleccionamos solo las columnas que tiene sentido editar para no marear al usuario
                    query_traer_piezas = f"SELECT id, descripcion, material, cantidad, peso_total, espesor, detalles FROM items_pedido WHERE pedido_id = {id_pedido_interno} ORDER BY id"
                    df_piezas_actuales = pd.read_sql(query_traer_piezas, conn_piezas)
                    conn_piezas.close()
                    
                    if df_piezas_actuales.empty:
                        st.warning("⚠️ Este pedido no tiene piezas registradas (probablemente fue afectado por el error anterior de guardado).")
                    else:
                        st.info("💡 **Instrucciones:** Haz doble clic en cualquier celda de la tabla para modificar su valor (como en Excel). Luego presiona el botón Guardar.")
                        
                        # 3. LA MAGIA: st.data_editor convierte el dataframe en una tabla editable
                        # Bloqueamos la columna 'id' para que el usuario no pueda romper la relación de la base de datos
                        df_piezas_modificadas = st.data_editor(
                            df_piezas_actuales, 
                            disabled=["id"], 
                            use_container_width=True,
                            hide_index=True,
                            key=f"editor_piezas_{id_pedido_interno}"
                        )
                        
                        # 4. Guardamos los cambios
                        if st.button("💾 Guardar Cambios en las Piezas", type="primary"):
                            conn_upd = get_connection()
                            c_upd = conn_upd.cursor()
                            
                            # Recorremos la tabla que el usuario acaba de editar en pantalla
                            for index, fila in df_piezas_modificadas.iterrows():
                                query_actualizar_pieza = """
                                    UPDATE items_pedido 
                                    SET descripcion = %s, material = %s, cantidad = %s, peso_total = %s, espesor = %s, detalles = %s
                                    WHERE id = %s
                                """
                                # Inyectamos los nuevos valores. El int() y float() aseguran que no explote si el usuario escribe mal un número
                                c_upd.execute(query_actualizar_pieza, (
                                    str(fila['descripcion']).strip(),
                                    str(fila['material']).strip(),
                                    int(fila['cantidad']), 
                                    float(fila['peso_total']), 
                                    float(fila['espesor']),
                                     
                                    str(fila['detalles']).strip(), 
                                    int(fila['id'])
                                ))
                                
                            conn_upd.commit()
                            conn_upd.close()
                            
                            st.success("✅ ¡Especificaciones actualizadas correctamente en la base de datos!")
                            import time
                            time.sleep(1.5) # Pausa dramática para que lean el mensaje
                            st.rerun()
                            
                except Exception as e:
                    st.error(f"Error al cargar o guardar las piezas: {e}")
        st.markdown("---")
        # =========================================================

        st.markdown("#### 🔍 Ver Detalle y Medidas de un Pedido")
        st.caption("Selecciona un pedido para revisar sus especificaciones, descargar el comprobante o generar el PDF oficial.")
        
        # --- NUEVO: Botones para filtrar el estado ---
        filtro_estado = st.radio(
            "Filtrar lista por estado:",
            ["Todos", "Pendiente", "En Proceso", "Terminado"],
            horizontal=True
        )
        
        col_b1, col_b2 = st.columns([1, 2])
        
        # Limpieza de columnas
        for c in ['num_pedido', 'obra_codigo', 'id']:
            if c in dfp.columns:
                dfp[c] = dfp[c].astype(str).str.strip()

        # --- NUEVO: Aplicar el filtro a la base de datos ---
        if filtro_estado == "Todos":
            df_filtrado = dfp
        else:
            df_filtrado = dfp[dfp['estado'] == filtro_estado]

        fila_ped = None # Inicializamos en None por si la lista queda vacía

        with col_b1:
            # Solo mostramos el selectbox si hay pedidos que coincidan con el filtro
            if not df_filtrado.empty:
                pedido_a_ver = st.selectbox(
                    "Seleccionar Pedido:", 
                    df_filtrado['num_pedido'].astype(str) + " / " + df_filtrado['obra_codigo'], 
                    key="ver_detalles_ped_final"
                )
                fila_ped = df_filtrado[df_filtrado['num_pedido'].astype(str) + " / " + df_filtrado['obra_codigo'] == pedido_a_ver].iloc[0]
            else:
                st.info(f"No hay pedidos en estado: {filtro_estado}")

        with col_b2:
            if fila_ped is not None:
                st.markdown("<br>", unsafe_allow_html=True)
                id_ver = str(fila_ped['id']).strip()
                num_ped_ver = str(fila_ped['num_pedido']).strip()
                fuente_pedido = str(fila_ped.get('fuente', '')).strip().lower()

                conn_ver = get_connection()
                df_items_raw = pd.read_sql(f"SELECT * FROM items_pedido WHERE TRIM(CAST(pedido_id AS TEXT))='{id_ver}' OR TRIM(CAST(pedido_id AS TEXT))='{num_ped_ver}'", conn_ver)
                obs_query = pd.read_sql(f"SELECT observaciones, men FROM pedidos WHERE TRIM(CAST(id AS TEXT))='{id_ver}'", conn_ver)
                conn_ver.close()
                
                men_txt = ""
                obs_txt = ""
                if not obs_query.empty:
                    obs_val = obs_query.iloc[0]['observaciones']
                    obs_txt = str(obs_val).strip() if obs_val is not None and str(obs_val) not in ['None', 'nan'] else ""
                    if 'men' in obs_query.columns:
                        men_val = obs_query.iloc[0]['men']
                        men_txt = str(men_val).strip() if men_val is not None and str(men_val) not in ['None', 'nan'] else ""

        if fila_ped is not None:
            alertas_ui = []
            if "Aislación" in str(fila_ped.get('fuente', '')): alertas_ui.append("🧊 AISLACIÓN INTERIOR")
            if "Forro Metálico" in str(fila_ped.get('fuente', '')): alertas_ui.append("🛡️ FORRO METÁLICO")

            if alertas_ui or men_txt or obs_txt:
                msj = ""
                if alertas_ui: msj += f"**⚠️ ATENCIÓN:** Este pedido incluye **{', '.join(alertas_ui)}**\n\n"
                if men_txt: msj += f"**👤 MEN:** {men_txt} \n"
                if obs_txt: msj += f"**📝 Comentarios:** {obs_txt}"
                st.warning(msj)

                # 📊 TABLA DE MEDIDAS A PANTALLA COMPLETA
    if fila_ped is not None:
        st.markdown("##### 📏 Medidas y Especificaciones del Pedido")
        if not df_items_raw.empty:
            
            # 1. Copiamos la tabla original para no alterar la base de datos
            df_vista = df_items_raw.copy()
            
            # 2. LISTA NEGRA: Eliminamos EXCLUSIVAMENTE sistema y precios totales
            columnas_ocultas = ['id', 'pedido_id', 'created_at', 'total_linea', 'origen_precio']
            df_vista = df_vista.drop(columns=[c for c in columnas_ocultas if c in df_vista.columns], errors='ignore')
            
            # 3. ORDEN ESTRICTO: Forzamos que las medidas y detalles vayan primero (incluimos plural y singular por si acaso)
            orden_preferido = ['item_numero', 'descripcion', 'cantidad', 'detalle', 'detalles', 'peso_total', 'espesor', 'material', 'unidad_cobro', 'precio_unitario']
            
            # Rescatamos las columnas preferidas que sí existen, y luego agregamos cualquier otra sobrante al final
            cols_ordenadas = [c for c in orden_preferido if c in df_vista.columns]
            cols_restantes = [c for c in df_vista.columns if c not in cols_ordenadas]
            
            df_vista = df_vista[cols_ordenadas + cols_restantes]
            
            # 4. Mostramos la tabla desplegada
            st.dataframe(df_vista, use_container_width=True, hide_index=True)
        else:
            st.info("💡 No hay desglose de piezas registrado para este pedido.")

        st.divider()

        col_left, col_right = st.columns(2)
        
        with col_left:
            st.markdown("##### 📄 Comprobante Original")
            if fila_ped is not None:
                ruta_ex = str(fila_ped.get('ruta_excel', '')).strip()
                if ruta_ex and ruta_ex not in ['None', 'nan'] and os.path.exists(ruta_ex):
                    with open(ruta_ex, "rb") as f:
                        st.download_button("📥 Descargar Excel Original", f, file_name=os.path.basename(ruta_ex), key="dl_excel_orig")
                else:
                    st.warning("💡 *Planilla física no alojada en caché (Se puede construir PDF desde Base de Datos).*")

        with col_right:
            st.markdown("##### 🚀 Transformación a Visor Rápido 🔗")
            st.info("⚡ Optimizado: No consume recursos del servidor.")

            if fila_ped is None:
                st.error("❌ No hay ningún pedido seleccionado.")
            else:
                # 1. MANTENEMOS TU CÓDIGO ORIGINAL PARA EXTRAER LAS PIEZAS (Excel o Manual)
                ruta_ex = str(fila_ped.get('ruta_excel', '')).strip()
                if ruta_ex in ['None', 'nan', '']: ruta_ex = ""
                fuente_pedido = str(fila_ped.get('fuente', '')).strip().lower()
                es_masiva = ruta_ex.endswith(('.xlsx', '.xls', '.xlsm')) or "excel" in fuente_pedido or "masiva" in fuente_pedido

                df_para_pdf = pd.DataFrame()

                if es_masiva and ruta_ex and os.path.exists(ruta_ex):
                    try:
                        df_raw = pd.read_excel(ruta_ex, header=None)
                        start_row = 28
                        for idx, row_vals in df_raw.iterrows():
                            if str(row_vals[0]).strip().upper() == "Nº" or "DESCRIPCION" in str(row_vals[5]).strip().upper():
                                start_row = idx + 1
                                break
                        
                        clean_rows = []
                        for idx in range(start_row, len(df_raw)):
                            r_val = df_raw.iloc[idx]
                            item_id = r_val[0]
                            if pd.isna(item_id) or str(item_id).strip() == "": continue
                            
                            tipo_pieza = str(r_val[5]).strip()
                            val_a = str(r_val[9]).strip() if pd.notna(r_val[9]) else ""
                            val_b = str(r_val[10]).strip() if pd.notna(r_val[10]) else ""
                            val_h = str(r_val[18]).strip() if pd.notna(r_val[18]) else ""
                            val_ue = str(r_val[26]).strip() if pd.notna(r_val[26]) else ""
                            val_us = str(r_val[28]).strip() if pd.notna(r_val[28]) else ""
                            
                            dims = []
                            if val_a: dims.append(f"A:{val_a}cm")
                            if val_b: dims.append(f"B:{val_b}cm")
                            if val_h: dims.append(f"H:{val_h}")
                            
                            parts = []
                            if dims: parts.append("Dim: " + " ".join(dims))
                            if val_ue or val_us: parts.append(f"Unión: {val_ue} / {val_us}".strip(" /"))
                            detalles_finales_str = " | ".join(parts)
                            
                            clean_rows.append({
                                'item_numero': str(item_id).strip(),
                                'descripcion': tipo_pieza,
                                'detalles': detalles_finales_str,
                                'cantidad': r_val[8] if pd.notna(r_val[8]) else 1,
                                'espesor': r_val[31] if pd.notna(r_val[31]) else 0.5,
                                'peso_total': r_val[33] if pd.notna(r_val[33]) else 0.0
                            })
                        df_para_pdf = pd.DataFrame(clean_rows)
                    except Exception as e:
                        pass # Si el excel falla silenciosamente, usará la base de datos

                # Si no era masiva, usamos las piezas de la base de datos
                if df_para_pdf.empty:
                    if 'df_items_raw' in locals() and not df_items_raw.empty:
                        df_para_pdf = df_items_raw.copy()
                        if 'item_numero' not in df_para_pdf.columns and 'item_num' in df_para_pdf.columns:
                            df_para_pdf['item_numero'] = df_para_pdf['item_num']
                
                # 2. GENERACIÓN DEL VISOR HTML (AHORA CON ESPESOR)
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

        # -----------------------------------------------------
                # NUEVO BLOQUE: Visor HTML de Taller
                # -----------------------------------------------------
                filas_html = ""
                suma_kilos_taller = 0.0
                material_taller = "No especificado"

                if not df_para_pdf.empty:
                    # Detectamos el material del primer ítem
                    if 'material' in df_para_pdf.columns:
                        material_taller = str(df_para_pdf.iloc[0].get('material', 'Galvanizado')).strip()
                        if material_taller in ['nan', 'None', '']: material_taller = 'Galvanizado'

                    for _, row in df_para_pdf.iterrows():
                        desc = str(row.get('descripcion', '')).replace('nan', '')
                        det = str(row.get('detalles', '')).replace('nan', '')
                        esp = str(row.get('espesor', '')).replace('nan', '') 
                        
                        # Sumamos el peso y lo formateamos a 2 decimales
                        try: peso_val = float(row.get('peso_total', 0))
                        except: peso_val = 0.0
                        suma_kilos_taller += peso_val

                        filas_html += f"""
                        <tr>
                            <td style="padding: 8px; border: 1px solid #ddd; text-align: center;">{row.get('item_numero', '')}</td>
                            <td style="padding: 8px; border: 1px solid #ddd;">{desc}</td>
                            <td style="padding: 8px; border: 1px solid #ddd; text-align: center;">{row.get('cantidad', '')}</td>
                            <td style="padding: 8px; border: 1px solid #ddd;">{det}</td>
                            <td style="padding: 8px; border: 1px solid #ddd; text-align: center; font-weight: bold;">{esp}</td>
                            <td style="padding: 8px; border: 1px solid #ddd; text-align: center;">{peso_val:.2f}</td>
                        </tr>
                        """
                else:
                    filas_html = '<tr><td colspan="6" style="text-align:center; padding:10px;">No hay piezas registradas</td></tr>'

                # Extraemos la información extra (Aislación, Forro y Comentarios)
                fuente_txt = str(fila_ped.get('fuente', '')).lower()
                extras_taller = []
                if "aislación" in fuente_txt or "aislacion" in fuente_txt: extras_taller.append("Aislación Interior")
                if "forro" in fuente_txt: extras_taller.append("Forro Metálico")
                str_extras = " | ".join(extras_taller) if extras_taller else "Ninguno"

                obs_taller = str(fila_ped.get('observaciones', '')).strip()
                if obs_taller in ['nan', 'None', '']: obs_taller = "Sin observaciones adicionales."

                num_ped_limpio = str(fila_ped['num_pedido']).strip().upper().replace("OT-", "").replace("OT", "")
                obra_limpia = str(fila_ped['obra_codigo']).replace('/', '-').replace('\\', '-')
                titulo_pdf = f"Orden_Fabricacion_OT-{num_ped_limpio}_{obra_limpia}"

                html_taller = f"""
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
                        .btn-magico {{ background-color: #ff4b4b; color: white; padding: 15px 30px; border: none; border-radius: 8px; font-size: 18px; cursor: pointer; transition: 0.3s; box-shadow: 0 4px 6px rgba(0,0,0,0.1); font-weight: bold; }}
                        .btn-magico:hover {{ background-color: #e03e3e; }}
                        table {{ width: 100%; border-collapse: collapse; margin-top: 20px; font-size: 14px; }}
                        th {{ background-color: #1a4a75; color: white; padding: 10px; border: 1px solid #ddd; }}
                        .header-container {{ display: flex; justify-content: space-between; align-items: center; margin-bottom: 20px; }}
                        .header-center {{ flex: 2; text-align: center; }}
                        .header-side {{ flex: 1; }}
                        .header-right {{ text-align: right; }}
                    </style>
                </head>
                <body>
                    <div class="no-imprimir" style="text-align: center; margin-bottom: 30px; background-color: #fff3f3; padding: 20px; border-radius: 10px; border: 2px dashed #ff4b4b;">
                        <h3 style="margin-top:0; color:#333;">🏭 Orden de Fabricación para Taller</h3>
                        <p style="color:#666;">Documento con logotipos incrustados. Haz clic en el botón rojo para imprimir o guardar.</p>
                        <button class="btn-magico" onclick="window.print()">🖨️ Imprimir / Guardar PDF Oficial</button>
                    </div>

                    <div id="documento-oficial">
                        <div class="header-container">
                            <div class="header-side">{html_logo}</div>
                            <div class="header-center">
                                <h3 style="color: #555; margin: 0;">Orden de Fabricación</h3>
                                <p style="margin: 5px 0 0 0; color: #777;">Documento Oficial de Taller</p>
                            </div>
                            <div class="header-side header-right">{html_iso}</div>
                        </div>
                        
                        <hr style="border: 1px solid #ccc; margin: 20px 0;">
                        
                        <table style="width: 100%; margin-bottom: 20px; font-size: 16px; border:none;">
                            <tr>
                                <td style="border:none;"><strong>Pedido N°:</strong> {fila_ped['num_pedido']}</td>
                                <td style="border:none; text-align: right; color: #1a4a75;"><strong>Kg Estimados Totales:</strong> {suma_kilos_taller:.2f} Kg</td>
                            </tr>
                            <tr>
                                <td style="border:none; padding-top: 10px;"><strong>Obra:</strong> {fila_ped['obra_codigo']}</td>
                                <td style="border:none; padding-top: 10px; text-align: right;"><strong>Solicitante:</strong> {fila_ped.get('quien_envia', 'N/A')}</td>
                            </tr>
                            <tr>
                                <td colspan="2" style="border:none; padding-top: 15px; border-top: 1px dashed #ccc; margin-top: 15px;">
                                    <strong>Material Principal:</strong> {material_taller} &nbsp;&nbsp;|&nbsp;&nbsp; <strong>Condición Extra:</strong> <span style="color:#e74c3c; font-weight:bold;">{str_extras}</span>
                                </td>
                            </tr>
                            <tr>
                                <td colspan="2" style="border:none; padding-top: 10px;">
                                    <strong>Comentarios del Pedido:</strong> {obs_taller}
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
                                    <th>Espesor</th> <th>Peso (Kg)</th>
                                </tr>
                            </thead>
                            <tbody>
                                {filas_html}
                            </tbody>
                        </table>
                        
                        <br><br><br>
                    </div>
                </body>
                </html>
                """

                st.download_button(
                    label="📄 Descargar Visor de Fabricación (Taller)",
                    data=html_taller,
                    file_name=f"{titulo_pdf}.html",
                    mime="text/html",
                    type="primary",
                    use_container_width=True
                )
                st.caption("💡 Aparecerá en las descargas de tu navegador: **dale un solo clic ahí para abrirlo** en una nueva pestaña al instante.")

        st.subheader("🚀 Fila de Producción y Urgencias")
        pend_fifo = dfp[dfp['estado']=='Pendiente'].copy()
        terminados_hist = dfp[dfp['estado'] == 'Terminado'].copy()
        
        if not terminados_hist.empty:
            terminados_hist['dias_demora'] = (pd.to_datetime(terminados_hist['fecha_termino'], format='mixed', errors='coerce') - pd.to_datetime(terminados_hist['fecha_recepcion'], format='mixed', errors='coerce')).dt.days
            terminados_hist['dias_demora'] = terminados_hist['dias_demora'].apply(lambda x: 1 if pd.isna(x) or x <= 0 else x)
            promedio_dias_real = round(terminados_hist['dias_demora'].mean(), 1)
        else:
            promedio_dias_real = 2.0

        if not pend_fifo.empty:
            c_urg1, c_urg2 = st.columns([3, 1])
            with c_urg1:
                pedido_a_cambiar = st.selectbox("Cambiar nivel de prioridad del pedido:", pend_fifo['num_pedido'].astype(str) + " / " + pend_fifo['obra_codigo'])
                id_urgencia = pend_fifo[pend_fifo['num_pedido'].astype(str) + " / " + pend_fifo['obra_codigo'] == pedido_a_cambiar].iloc[0]['id']
            with c_urg2:
                nuevo_nivel = st.radio("Estado:", ["Normal", "ALTA"], horizontal=True)
                if st.button("Aplicar Nivel", key="btn_ap_nivel"):
                    conn = get_connection(); c = conn.cursor()
                    c.execute("UPDATE pedidos SET nivel_urgencia=%s WHERE id=%s", (nuevo_nivel, int(id_urgencia)))
                    conn.commit(); conn.close(); st.success("Prioridad actualizada"); st.rerun()

            pend_fifo['sort_urgencia'] = pend_fifo['nivel_urgencia'].apply(lambda x: 0 if str(x) == 'ALTA' else 1)
            pend_fifo['fecha_recepcion'] = pd.to_datetime(pend_fifo['fecha_recepcion'], format='mixed', errors='coerce')
            pend_fifo = pend_fifo.sort_values(by=['sort_urgencia', 'fecha_recepcion'])
            pend_fifo['Turno_Fila'] = range(1, len(pend_fifo) + 1)
            
            def calcular_entrega(row):
                dias_carga = row['Turno_Fila'] * 0.5
                dias_redondeados = int(np.ceil(dias_carga))
                base_date = max(row['fecha_recepcion'], pd.Timestamp(datetime.now())) if not pd.isna(row['fecha_recepcion']) else pd.Timestamp(datetime.now())
                return (base_date + BusinessDay(dias_redondeados)).date()
                
            pend_fifo['Entrega Estimada'] = pend_fifo.apply(calcular_entrega, axis=1)

            st.dataframe(pend_fifo[['Turno_Fila', 'nivel_urgencia', 'num_pedido', 'obra_codigo', 'quien_envia', 'fecha_recepcion', 'Entrega Estimada']], use_container_width=True, hide_index=True)

            with st.expander("Ver Herramienta de Correos y Notificaciones", expanded=False):
                st.markdown("##### ✉️ PASO 1: Notificar Programación al Cliente")
                st.info(f"El promedio de entrega histórico del taller es de **{promedio_dias_real} días**.")
                sel_p = st.selectbox("Seleccionar Pedido a notificar:", pend_fifo['num_pedido'].astype(str) + " / " + pend_fifo['obra_codigo'])
                d = pend_fifo[pend_fifo['num_pedido'].astype(str) + " / " + pend_fifo['obra_codigo'] == sel_p].iloc[0]
                
                solicitante_db = str(d.get('quien_envia', '')).strip()
                correo_destino = ""
                if solicitante_db and solicitante_db != "nan":
                    try:
                        conn_c = get_connection()
                        df_correo = pd.read_sql(f"SELECT correo FROM directorio_solicitantes WHERE nombre='{solicitante_db}'", conn_c)
                        conn_c.close()
                        if not df_correo.empty: correo_destino = str(df_correo.iloc[0]['correo']).strip()
                    except: pass

                asunto_correo = f"Programación de Fabricación - Pedido N° {d['num_pedido']} - Obra {d['obra_codigo']}"
                fecha_est_str = d['Entrega Estimada'].strftime('%d/%m/%Y')
                
                texto_html = f"""Estimados,\n
Junto con saludar, informamos que su pedido ha sido ingresado exitosamente a nuestro sistema y se encuentra en cola de fabricación.\n
Para garantizar la equidad y transparencia, la producción se programa estrictamente por orden de llegada.\n
Actualmente, su pedido se encuentra en el Turno N° {d['Turno_Fila']} de nuestra fila de pendientes.\n\n
Información importante de plazos:\n
- El promedio histórico de respuesta de nuestro taller es de {promedio_dias_real} días de fabricación.\n
- El plazo máximo estandarizado es de hasta 5 días hábiles.\n\n
➡️ En base a la carga de trabajo actual, la fecha estimada de entrega para su pedido es el {fecha_est_str}\n\n
Agradecemos su comprensión.\nDepartamento de Producción - Termofrio SPA"""
                
                if correo_destino: st.success(f"✅ Se asoció el correo: {correo_destino}")
                else: st.warning(f"⚠️ No se encontró correo para '{solicitante_db}'. Puedes agregarlo en la pestaña de Configuración.")

                if correo_destino:
                    subj_enc = urllib.parse.quote(asunto_correo)
                    body_enc = urllib.parse.quote(texto_html)
                    mailto_url = f"mailto:{correo_destino}?subject={subj_enc}&body={body_enc}"
                    st.link_button("📧 Enviar Notificación por Correo", mailto_url, type="primary")

        st.divider()

        c1, c2 = st.columns(2)
        with c1:
            st.subheader("✅ PASO 2: Avance y Cierre (Taller)")
            st.caption("Registra salidas parciales o finaliza la orden por completo.")
            
            pend = dfp[dfp['estado']=='Pendiente']
            if not pend.empty:
                sel_pedido = st.selectbox("Seleccionar Pedido Activo:", pend['num_pedido'].astype(str) + " / " + pend['obra_codigo'], key="sel_avance")
                id_c = pend[pend['num_pedido'].astype(str) + " / " + pend['obra_codigo']==sel_pedido].iloc[0]['id']
                
                # ⚙️ CREACIÓN SILENCIOSA DE TABLA (Se ejecuta sola si no existe)
                conn = get_connection(); c = conn.cursor()
                try:
                    c.execute('''CREATE TABLE IF NOT EXISTS entregas_parciales (id SERIAL PRIMARY KEY, pedido_id INTEGER, fecha TIMESTAMP, kilos REAL, comentario TEXT)''')
                    conn.commit()
                except: pass
                conn.close()

                # 🗂️ PESTAÑAS PARA SEPARAR EL "GOTEO" DEL "CIERRE"
                tab_parcial, tab_cierre = st.tabs(["📦 Registrar Parcialidad", "🛑 Cierre Definitivo"])
                
                with tab_parcial:
                    st.info("Anota los kilos y piezas que se van en este camión.")
                    with st.form("form_parcial"):
                        kilos_parcial = st.number_input("Kilos de esta entrega (Kg)", min_value=0.0, format="%.2f")
                        comentario_parcial = st.text_input("Detalle de piezas (Ej: 50 ductos rectos, 2 curvas)")

                        if st.form_submit_button("Guardar Salida Parcial"):
                            if kilos_parcial >= 0 and comentario_parcial:
                                from datetime import timedelta, datetime
                                from pandas.tseries.offsets import BusinessDay
                                
                                conn = get_connection(); c = conn.cursor()
                                fecha_ahora = datetime.now()
                                
                                # 1. Guardamos el registro de la entrega parcial (ESTO SE MANTIENE)
                                c.execute("INSERT INTO entregas_parciales (pedido_id, fecha, kilos, comentario) VALUES (%s, %s, %s, %s)", (int(id_c), fecha_ahora, kilos_parcial, comentario_parcial))
                                
                                if kilos_parcial == 0.0 or kilos_parcial == 0:
                                    # ---> NUEVA LÓGICA PARA KILOS 0 (RENOVACIÓN DE FECHAS) <---
                                    # Calculamos 5 días hábiles desde hoy para que el semáforo no muestre "Error"
                                    nueva_fecha_limite = (pd.Timestamp(fecha_ahora) + BusinessDay(5)).date()
                                    
                                    query_update = """
                                        UPDATE pedidos 
                                        SET fecha_recepcion = %s, fecha_limite = %s 
                                        WHERE id = %s
                                    """
                                    c.execute(query_update, (fecha_ahora.strftime('%Y-%m-%d %H:%M:%S'), str(nueva_fecha_limite), int(id_c)))
                                    conn.commit(); conn.close()
                                    
                                    st.success(f"✅ ¡Plazo renovado! Nueva fecha límite: {nueva_fecha_limite}")
                                    st.rerun()
                                else:
                                    # ---> LÓGICA ORIGINAL PARA KILOS > 0 <---
                                    # 2. EL EFECTO RELOJ DE ARENA: Calculamos nueva fecha límite (Hoy + 5 días)
                                    dias_extra = 5 
                                    nueva_fecha_limite = (fecha_ahora + timedelta(days=dias_extra)).date()
                                    
                                    # 3. Actualizamos silenciosamente la fecha límite del pedido maestro
                                    c.execute("UPDATE pedidos SET fecha_limite = %s WHERE id = %s", (str(nueva_fecha_limite), int(id_c)))
                                    conn.commit(); conn.close()
                                    
                                    st.success(f"✅ ¡Entrega parcial guardada! El plazo se ha renovado por {dias_extra} días más.")
                                    st.rerun()
                            else:
                                st.warning("⚠️ Ingresa los kilos y un comentario para poder registrar.")

                    
                    # 📊 TABLA DE HISTORIAL DE ENTREGAS Y COMPROBANTES
                    conn=get_connection()
                    try:
                        df_historial = pd.read_sql(f"SELECT id, fecha, kilos, comentario FROM entregas_parciales WHERE pedido_id={int(id_c)} ORDER BY fecha DESC", conn)
                        if not df_historial.empty:
                            st.markdown("##### 📜 Historial de envíos de esta OT")
                            
                            # Damos formato a la tabla para la pantalla
                            df_mostrar = df_historial.copy()
                            df_mostrar['fecha_str'] = pd.to_datetime(df_mostrar['fecha']).dt.strftime('%d-%m-%Y %H:%M')
                            st.dataframe(df_mostrar[['fecha_str', 'kilos', 'comentario']].rename(columns={'fecha_str': 'Fecha', 'kilos': 'Kilos', 'comentario': 'Detalle'}), hide_index=True, use_container_width=True)
                            
                            kilos_acumulados = df_historial['kilos'].sum()
                            st.success(f"⚖️ **Total Acumulado Despachado:** {kilos_acumulados:.1f} Kg")
                            
                            # ---------------------------------------------------------
                            # 🗑️ NUEVO: PANEL PARA ELIMINAR ERRORES EN PARCIALIDADES
                            # ---------------------------------------------------------
                            st.markdown("---")
                            with st.expander("🗑️ ¿Anotaste un envío por error? Haz clic aquí para anularlo"):
                                # Usamos df_mostrar porque ya tiene la fecha con formato legible
                                opciones_borrar = df_mostrar['id'].astype(str) + " | Fecha: " + df_mostrar['fecha_str'] + " | " + df_mostrar['kilos'].astype(str) + " Kg"
                                parc_seleccionada = st.selectbox("Selecciona el envío que deseas eliminar:", opciones_borrar)
                        
                                if st.button("🚨 Eliminar Envío Seleccionado"):
                                    id_borrar = parc_seleccionada.split(" | ")[0].strip()
                                    try:
                                        conn_del = get_connection()
                                        c_del = conn_del.cursor()
                                        # ⚠️ Borramos directamente de la tabla entregas_parciales
                                        c_del.execute(f"DELETE FROM entregas_parciales WHERE id={int(id_borrar)}")
                                        conn_del.commit()
                                        conn_del.close()
                                        st.success("✅ ¡Envío anulado! Los kilos se han descontado del total.")
                                        st.rerun() # Refresca la pantalla mágicamente
                                    except Exception as e:
                                        st.error(f"Error al intentar borrar: {e}")

                            # --- 📄 SECCIÓN DE COMPROBANTES ---
                            st.markdown("---")
                            st.markdown("##### 📄 Generar Comprobante de Parcialidad")
                            
                            num_ped_p = sel_pedido.split(' / ')[0]
                            obra_ped_p = sel_pedido.split(' / ')[1]
                            
                            # Selector para elegir de cuál viaje queremos sacar el vale
                            sel_comp = st.selectbox("Selecciona la entrega para generar su vale:", df_mostrar['fecha_str'] + " | " + df_mostrar['kilos'].astype(str) + " Kg")
                            
                            if sel_comp:
                                # Rescatamos la fila exacta seleccionada
                                fila_comp = df_mostrar[df_mostrar['fecha_str'] + " | " + df_mostrar['kilos'].astype(str) + " Kg" == sel_comp].iloc[0]
                                
                                # 🔍 NUEVO: BÚSQUEDA AUTOMÁTICA DEL CORREO DEL SOLICITANTE
                                correo_destino_p = ""
                                try:
                                    conn_p = get_connection()
                                    df_quien = pd.read_sql(f"SELECT quien_envia FROM pedidos WHERE id={int(id_c)}", conn_p)
                                    if not df_quien.empty:
                                        quien_pidio = str(df_quien.iloc[0]['quien_envia']).strip()
                                        df_correo_p = pd.read_sql(f"SELECT correo FROM directorio_solicitantes WHERE nombre='{quien_pidio}'", conn_p)
                                        if not df_correo_p.empty:
                                            correo_destino_p = str(df_correo_p.iloc[0]['correo']).strip()
                                    conn_p.close()
                                except: pass

                                c1_comp, c2_comp = st.columns(2)
                                
                                # ⚠️ IMPORTANTE: Pon aquí el nombre exacto de tu archivo de timbre
                                ruta_timbre = "firma_timbre/timbre.png"  
                                
                                timbre_html = ""
                                if os.path.exists(ruta_timbre):
                                    with open(ruta_timbre, "rb") as img_file:
                                        img_base64 = base64.b64encode(img_file.read()).decode('utf-8')
                                        # Determinamos el tipo de imagen
                                        ext = ruta_timbre.split('.')[-1].lower()
                                        mime_t = f"image/{ext}" if ext in ['png', 'jpg', 'jpeg'] else "image/png"
                                        timbre_html = f'<img src="data:{mime_t};base64,{img_base64}" style="max-width: 250px; height: auto;">'
                                else:
                                    # Si te equivocas en el nombre, no se cae la app, solo muestra esto:
                                    timbre_html = f'<div style="color: red; font-weight: bold;">(Falta archivo: {ruta_timbre})</div>'

                                # 1. BOTÓN DE DESCARGA (Vale de Salida HTML - CON IMAGEN REAL)
                                html_vale = f"""
                                <html>
                                <body style="font-family: Arial, sans-serif; padding: 40px; max-width: 800px; margin: auto;">
                                    <div style="text-align: center;">
                                        <h1 style="color: #1a4a75; margin-bottom: 0;">TERMOFRIO SPA</h1>
                                        <h3 style="color: #555; margin-top: 5px;">Vale de Salida a Terreno (Entrega Parcial)</h3>
                                    </div>
                                    <hr style="border: 1px solid #ccc; margin: 20px 0;">
                                    <table style="width: 100%; margin-bottom: 20px; font-size: 16px;">
                                        <tr>
                                            <td><strong>Pedido N°:</strong> {num_ped_p}</td>
                                            <td style="text-align: right;"><strong>Fecha de Salida:</strong> {fila_comp['fecha_str']}</td>
                                        </tr>
                                        <tr>
                                            <td colspan="2" style="padding-top: 10px;"><strong>Obra / Destino:</strong> {obra_ped_p}</td>
                                        </tr>
                                    </table>
                                    <table border="1" style="border-collapse: collapse; width: 100%; text-align: left; font-size: 16px;">
                                        <tr>
                                            <th style="padding: 12px; background-color: #1a4a75; color: white;">Detalle de Piezas Transportadas</th>
                                            <th style="padding: 12px; background-color: #1a4a75; color: white; width: 150px; text-align: center;">Peso (Kg)</th>
                                        </tr>
                                        <tr>
                                            <td style="padding: 15px;">{fila_comp['comentario']}</td>
                                            <td style="padding: 15px; font-weight: bold; text-align: center;">{fila_comp['kilos']} Kg</td>
                                        </tr>
                                    </table>
                                    <br><br><br>
                                    <div style="text-align: center; margin-top: 20px;">
                                        {timbre_html}
                                    </div>
                                </body>
                                </html>
                                """
                                
                                with c1_comp:
                                    # 🏷️ ARMADO DEL NOMBRE DINÁMICO PARA EL VALE
                                    num_limpio = str(num_ped_p).strip().upper().replace("OT-", "").replace("OT", "")
                                    obra_limpia = str(obra_ped_p).replace('/', '-').replace('\\', '-')
                                    nombre_archivo_vale = f"Vale Parcial OT-{num_limpio} {obra_limpia}.html"
                                    
                                    st.download_button(
                                        label="📄 Descargar Vale de Salida",
                                        data=html_vale,
                                        file_name=nombre_archivo_vale,
                                        mime="text/html",
                                        type="primary",
                                        use_container_width=True
                                    )
                                    st.caption("💡 Haz doble clic en el archivo descargado para abrirlo y presiona **Ctrl + P** para guardarlo como PDF o imprimirlo.")
                                
                                # 2. BOTÓN DE CORREO (Aviso específico con destinatario automático)
                                with c2_comp:
                                    asunto_p = f"Aviso de Despacho Parcial - Pedido N° {num_ped_p} - Obra {obra_ped_p}"
                                    cuerpo_p = f"Estimados,\n\nJunto con saludar, informamos que se ha despachado un viaje parcial correspondiente a su Pedido N° {num_ped_p} (Obra: {obra_ped_p}).\n\nDETALLE DE ESTE CAMIÓN:\n- Kilos de esta entrega: {fila_comp['kilos']} Kg.\n- Detalle de piezas: {fila_comp['comentario']}\n\n- Total Acumulado en Obra a la fecha: {kilos_acumulados:.1f} Kg.\n\nFavor revisar la carga al momento de la recepción física y recordar adjuntar el vale de salida a este correo como respaldo.\n\nSaludos cordiales,\nDepartamento de Producción - Termofrio SPA"
                                    
                                    import urllib.parse
                                    subj_p_enc = urllib.parse.quote(asunto_p)
                                    body_p_enc = urllib.parse.quote(cuerpo_p)
                                    mailto_p = f"mailto:{correo_destino_p}?subject={subj_p_enc}&body={body_p_enc}"
                                    
                                    boton_html_p = f"""
                                    <a href="{mailto_p}" style="text-decoration: none;">
                                        <div style="background-color: #FF4B4B; color: white; padding: 10px 20px; border-radius: 8px; text-align: center; font-weight: bold; font-family: sans-serif; cursor: pointer;">
                                            📧 Notificar este camión
                                        </div>
                                    </a>
                                    """
                                    st.markdown(boton_html_p, unsafe_allow_html=True)
                                    
                                    if correo_destino_p:
                                        st.success(f"✅ Se enviará a: {correo_destino_p}")
                                    else:
                                        st.warning("⚠️ No se encontró el correo del solicitante.")
                                    st.caption("💡 Abre el borrador para enviar. **Debes adjuntar manualmente** el vale descargado.")

                    except Exception as e: 
                        st.error(f"Error cargando historial: {e}")
                    conn.close()

                with tab_cierre:
                    st.warning("⚠️ Usa esto solo cuando ya no quede ninguna pieza por fabricar de esta orden.")
                    peso_r = st.number_input("Peso Total Final (Suma total de todas las entregas)", min_value=0.0, format="%.2f")
                    fecha_c = st.date_input("Fecha Término", value=datetime.now())
                    if st.button("Confirmar Cierre Final", key="btn_cierre", type="primary"):
                        conn=get_connection(); c=conn.cursor()
                        c.execute("UPDATE pedidos SET estado='Terminado', fecha_termino=%s, kg_reales=%s WHERE id=%s", (fecha_c, peso_r, int(id_c)))
                        conn.commit(); conn.close(); st.success("Cerrado y guardado en historial."); st.rerun()
            else:
                st.info("No hay pedidos pendientes en taller.")

        with c2:
            st.subheader("📄 PASO 3: Generar PDF Final de Despacho")
            st.caption("Generación automática del PDF finalizado.")
            term = dfp[(dfp['estado'] == 'Terminado') & (dfp['estado_despacho'] != 'Despachado')]
            if not term.empty:
                sel_pdf = st.selectbox("Seleccionar Pedido Terminado:", term['num_pedido'].astype(str) + " / " + term['obra_codigo'])
                
                if st.button("🚀 Procesar PDF Automático", key="btn_proc_pdf"):
                    fila_pdf = term[term['num_pedido'].astype(str) + " / " + term['obra_codigo']==sel_pdf].iloc[0]
                    
                    with st.spinner("Transformando Excel a PDF Oficial de Despacho..."):
                     fuente_bd = str(fila_pdf.get('fuente', '')).strip()
                    ruta_excel_bd = str(fila_pdf.get('ruta_excel', ''))
                    if ruta_excel_bd.lower() == 'nan': ruta_excel_bd = ""
                    ruta_excel_bd = ruta_excel_bd.strip()
                    
                    es_masiva = (fuente_bd == 'Carga Masiva')
                    ruta_documento = None
                    
                    if es_masiva and ruta_excel_bd and os.path.exists(ruta_excel_bd):
                        # 🪄 LA NUEVA BÓVEDA EN LA NUBE: Transformamos el Excel a PDF usando LibreOffice
                        try:
                            import subprocess
                            dir_salida = os.path.dirname(ruta_excel_bd)
                            # Comando que ordena a Linux convertir el archivo a PDF
                            comando = ["libreoffice", "--headless", "--convert-to", "pdf", ruta_excel_bd, "--outdir", dir_salida]
                            subprocess.run(comando, check=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
                            
                            nombre_base = os.path.splitext(os.path.basename(ruta_excel_bd))[0]
                            ruta_pdf_generado = os.path.join(dir_salida, f"{nombre_base}.pdf")
                            
                            if os.path.exists(ruta_pdf_generado):
                                ruta_documento = ruta_pdf_generado
                                st.success("✅ Planilla transformada a PDF con éxito (Mantiene diseño y timbre).")
                            else:
                                st.error("❌ Falló la transformación del archivo a PDF.")
                        except Exception as e:
                            st.error(f"❌ Error en el motor de conversión: Asegúrese de tener 'libreoffice' en packages.txt. Detalle: {e}")
                    else:
                        # ⚡ MODO MANUAL: Generamos el Visor HTML Ultrarrápido con Logos Reales
                        try:
                            conn_html = get_connection()
                            df_items = pd.read_sql(f"SELECT * FROM items_pedido WHERE pedido_id={int(fila_pdf['id'])}", conn_html)
                            conn_html.close()
                            
                            # -----------------------------------------------------
                            # NUEVO BLOQUE: Visor Comprobante Oficial (Para Correo)
                            # -----------------------------------------------------
                            filas_html = ""
                            suma_kilos_final = 0.0
                            material_final = "No especificado"

                            if not df_items.empty:
                                if 'material' in df_items.columns:
                                    material_final = str(df_items.iloc[0].get('material', 'Galvanizado')).strip()
                                    if material_final in ['nan', 'None', '']: material_final = 'Galvanizado'

                                for _, row in df_items.iterrows():
                                    desc = str(row.get('descripcion', '')).replace('nan', '')
                                    det = str(row.get('detalles', '')).replace('nan', '')
                                    
                                    try: peso_val = float(row.get('peso_total', 0))
                                    except: peso_val = 0.0
                                    suma_kilos_final += peso_val

                                    filas_html += f"""
                                    <tr>
                                        <td style="padding: 8px; border: 1px solid #ddd; text-align: center;">{row.get('item_numero', '')}</td>
                                        <td style="padding: 8px; border: 1px solid #ddd;">{desc}</td>
                                        <td style="padding: 8px; border: 1px solid #ddd; text-align: center;">{row.get('cantidad', '')}</td>
                                        <td style="padding: 8px; border: 1px solid #ddd;">{det}</td>
                                        <td style="padding: 8px; border: 1px solid #ddd; text-align: center;">{peso_val:.2f}</td>
                                    </tr>
                                    """
                            else:
                                filas_html = '<tr><td colspan="5" style="text-align:center; padding:10px;">No hay piezas detalladas</td></tr>'

                            # Extraer Logos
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
                            src_timbre = get_b64("firma_timbre/timbre") 

                            html_logo = f'<img src="{src_logo}" style="height: 60px;">' if src_logo else '<h1 style="color:#1a4a75; margin:0;">TERMOFRIO SPA</h1>'
                            html_iso = f'<img src="{src_iso}" style="height: 60px;">' if src_iso else ''
                            html_timbre = f'<img src="{src_timbre}" style="max-width: 250px;">' if src_timbre else '<div style="display:inline-block; border:3px solid #1a4a75; padding:20px 40px; border-radius:10px; color:#1a4a75; font-weight:bold;">TIMBRE TALLER TERMOFRIO</div>'

                            # Aislación y comentarios
                            fuente_txt2 = str(fila_pdf.get('fuente', '')).lower()
                            extras_final = []
                            if "aislación" in fuente_txt2 or "aislacion" in fuente_txt2: extras_final.append("Aislación Interior")
                            if "forro" in fuente_txt2: extras_final.append("Forro Metálico")
                            str_extras2 = " | ".join(extras_final) if extras_final else "Ninguno"

                            obs_final = str(fila_pdf.get('observaciones', '')).strip()
                            if obs_final in ['nan', 'None', '']: obs_final = "Sin observaciones adicionales."

                            num_ped_limpio = str(fila_pdf['num_pedido']).strip().upper().replace("OT-", "").replace("OT", "")
                            obra_limpia = str(fila_pdf['obra_codigo']).replace('/', '-').replace('\\', '-')
                            titulo_pdf = f"Comprobante OT-{num_ped_limpio} {obra_limpia}"

                            html_paso3 = f"""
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
                                    <h3 style="margin-top:0; color:#333;">📄 Visor de Documento Oficial</h3>
                                    <p style="color:#666;">Revisa que los datos estén correctos. Haz clic abajo para guardar el archivo definitivo.</p>
                                    <button class="btn-magico" onclick="window.print()">🖨️ Guardar como PDF / Imprimir</button>
                                </div>

                                <div id="documento-oficial">
                                    <div class="header-container">
                                        <div class="header-side">{html_logo}</div>
                                        <div class="header-center">
                                            <h3 style="color: #555; margin: 0;">Comprobante Oficial de Pedido</h3>
                                            <p style="margin: 5px 0 0 0; color: #777;">Documento Oficial Termofrio</p>
                                        </div>
                                        <div class="header-side header-right">{html_iso}</div>
                                    </div>
                                    
                                    <hr style="border: 1px solid #ccc; margin: 20px 0;">
                                    
                                    <table style="width: 100%; margin-bottom: 20px; font-size: 16px; border:none;">
                                        <tr>
                                            <td style="border:none;"><strong>Pedido N°:</strong> {fila_pdf['num_pedido']}</td>
                                            <td style="border:none; text-align: right; color: #1a4a75;"><strong>Kg Estimados Totales:</strong> {suma_kilos_final:.2f} Kg</td>
                                        </tr>
                                        <tr>
                                            <td style="border:none; padding-top: 10px;"><strong>Obra:</strong> {fila_pdf['obra_codigo']}</td>
                                            <td style="border:none; padding-top: 10px; text-align: right;"><strong>Solicitante:</strong> {fila_pdf.get('quien_envia', 'N/A')}</td>
                                        </tr>
                                        <tr>
                                            <td colspan="2" style="border:none; padding-top: 15px; border-top: 1px dashed #ccc; margin-top: 15px;">
                                                <strong>Material Principal:</strong> {material_final} &nbsp;&nbsp;|&nbsp;&nbsp; <strong>Condición Extra:</strong> <span style="color:#e74c3c; font-weight:bold;">{str_extras2}</span>
                                            </td>
                                        </tr>
                                        <tr>
                                            <td colspan="2" style="border:none; padding-top: 10px;">
                                                <strong>Comentarios del Pedido:</strong> {obs_final}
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
                                    
                                    <br><br><br>
                                    <div style="text-align: center; margin-top: 40px;">
                                        {html_timbre}
                                    </div>
                                </div>
                            </body>
                            </html>
                            """
                            
                            import tempfile
                            temp_dir = tempfile.gettempdir()
                            ruta_html = os.path.join(temp_dir, f"visor_ot_{fila_pdf['id']}.html")
                            with open(ruta_html, "w", encoding="utf-8") as f:
                                f.write(html_paso3)
                            
                            ruta_documento = ruta_html
                            st.success("⚡ Visor HTML ultrarrápido generado con logos y timbres incrustados.")
                        except Exception as e:
                            st.error(f"❌ Error al generar el visor HTML: {e}")
                    if ruta_documento:
                        st.session_state.pdf_tmp = ruta_documento
                        st.session_state.pdf_num = fila_pdf['num_pedido']
                        st.session_state.pdf_obra = fila_pdf['obra_codigo']
                        st.session_state.pdf_kg = fila_pdf.get('kg_reales', 0)  # 🔑 ESTA ES LA LÍNEA RECUPERADA
                        st.session_state.pdf_solic = str(fila_pdf.get('quien_envia', '')).strip() # 🔑 LA LÍNEA NUEVA

                # Generación del botón ÚNICO en formato PDF
                # =========================================================
                # 📥 MOSTRAR BOTONES DE DESCARGA Y CORREO (FUERA DEL SPINNER)
                # =========================================================
                if 'pdf_tmp' in st.session_state and os.path.exists(st.session_state.pdf_tmp):
                    st.markdown("<br>", unsafe_allow_html=True)
                    
                    # 🏷️ ARMADO DEL NOMBRE DINÁMICO (Ej: Pedido OT-85 TF-13655 SANTIAGO...)

                    # 📥 SECCIÓN DE DESCARGA (Inteligente para PDF o HTML con escudo protector)
            if 'pdf_tmp' in st.session_state and st.session_state.pdf_tmp and os.path.exists(st.session_state.pdf_tmp):
                ext = os.path.splitext(st.session_state.pdf_tmp)[1]
                num_ped = str(st.session_state.get('pdf_num', '')).strip().upper().replace("OT-", "").replace("OT", "")
                obra_ped = str(st.session_state.get('pdf_obra', '')).replace('/', '-').replace('\\', '-')
                nombre_archivo_final = f"Pedido OT-{num_ped} {obra_ped}"

                with open(st.session_state.pdf_tmp, "rb") as f:
                    if st.session_state.get("es_excel", False):
        
                        if not ext == ".xlsm":
                            st.download_button("📄 Descargar PDF Oficial de Excel", f, file_name=f"{nombre_archivo_final}{ext}", key="btn_dl_excel", type="primary")
                    else:
                        # Detectamos si lo que se generó fue el nuevo Visor HTML o un PDF antiguo
                        ext_manual = os.path.splitext(st.session_state.pdf_tmp)[1]
                        if ext_manual.lower() == ".html":
                            st.download_button("⬇️ Descargar Visor del Comprobante", f, file_name=f"{nombre_archivo_final}.html", mime="text/html", key="btn_dl_pdf", type="primary")
                            st.caption("💡 Abre el archivo descargado y presiona el botón azul gigante para guardarlo como PDF definitivo.")
                        else:
                            st.download_button("📄 Descargar PDF Oficial", f, file_name=f"{nombre_archivo_final}.pdf", key="btn_dl_pdf", type="primary")
                    
                    # 📬 SECCIÓN DE CORREO (Renombrada para no chocar con los PASOS)
                    st.markdown("---")
                    st.markdown("#### 📬 Enviar por Correo")
                    
                    correo_destino = ""
                    quien_envia = str(st.session_state.get('pdf_solic', '')).strip()
                    
                    if quien_envia and quien_envia != "nan":
                        try:
                            conn_c = get_connection()
                            df_correo = pd.read_sql(f"SELECT correo FROM directorio_solicitantes WHERE nombre='{quien_envia}'", conn_c)
                            conn_c.close()
                            if not df_correo.empty: 
                                correo_destino = str(df_correo.iloc[0]['correo']).strip()
                        except:
                            pass
                            
                    if correo_destino:
                        st.success(f"✅ Se asoció el correo de: {quien_envia} ({correo_destino})")
                    else:
                        st.warning(f"⚠️ No se encontró el correo de '{quien_envia}'.")

                    asunto_correo = f"Aviso de Despacho Listo - {nombre_archivo_final}"
                    
                    texto_correo = f"Estimados,\n\nJunto con saludar, informamos que su Pedido N° {num_ped} (Obra: {obra_ped}) se encuentra terminado y listo para retiro/despacho.\n\n⚖️ Peso Total Fabricado: {st.session_state.get('pdf_kg', 0)} Kg.\n\nFavor recordar adjuntar el documento oficial descargado de la plataforma a este correo para el respaldo.\n\nQuedamos a su disposición para coordinar la entrega.\n\nSaludos cordiales,\nDepartamento de Producción - Termofrio SPA"
                    
                    import urllib.parse
                    subj_enc = urllib.parse.quote(asunto_correo)
                    body_enc = urllib.parse.quote(texto_correo)
                    mailto_url = f"mailto:{correo_destino}?subject={subj_enc}&body={body_enc}"
                    
                    # 🚀 EL BOTÓN HTML (Sin el número "2")
                    boton_html = f"""
                    <a href="{mailto_url}" style="text-decoration: none;">
                        <div style="background-color: #FF4B4B; color: white; padding: 10px 20px; border-radius: 8px; text-align: center; font-weight: bold; font-family: sans-serif; cursor: pointer;">
                            📧 Abrir Borrador de Correo
                        </div>
                    </a>
                    <br>
                    """
                    st.markdown(boton_html, unsafe_allow_html=True)
                    
                    st.info("⚠️ Descarga el documento en el botón de arriba primero, y luego adjúntalo manualmente en la ventana de correo que se abrirá.")

        st.subheader("🚚 PASO 4: Registrar Salida a Terreno (Despacho)")
        st.caption("Marca los pedidos que ya fueron retirados físicamente del taller para descontarlos de la tarjeta de Listos en Taller.")
        
        if 'estado_despacho' not in dfp.columns: dfp['estado_despacho'] = 'En Taller'
        dfp['estado_despacho'] = dfp['estado_despacho'].fillna('En Taller')
        
        df_listos_taller = dfp[(dfp['estado'] == 'Terminado') & (dfp['estado_despacho'] != 'Despachado')].copy()
        
        if not df_listos_taller.empty:
            c_desp1, c_desp2 = st.columns([3, 1])
            with c_desp1:
                sel_despacho = st.selectbox("Seleccionar Pedido Entregado / Retirado:", df_listos_taller['num_pedido'].astype(str) + " / " + df_listos_taller['obra_codigo'])
            with c_desp2:
                st.markdown("<br>", unsafe_allow_html=True)
                if st.button("Marcar como Despachado 🚚", type="primary", use_container_width=True):
                    id_despacho = df_listos_taller[df_listos_taller['num_pedido'].astype(str) + " / " + df_listos_taller['obra_codigo'] == sel_despacho].iloc[0]['id']
                    conn = get_connection(); c = conn.cursor()
                    fecha_hoy = datetime.now().date()
                    c.execute("UPDATE pedidos SET estado_despacho='Despachado', fecha_despacho=%s WHERE id=%s", (fecha_hoy, int(id_despacho)))
                    conn.commit(); conn.close()
                    st.success("¡Pedido marcado como despachado!")
                    st.rerun()
        else:
            st.info("Todos los pedidos terminados ya han sido despachados a terreno.")

        st.divider()
        with st.expander("Borrar Pedido"):
            dfp['display_del'] = "ID: " + dfp['id'].astype(str) + " | Pedido: " + dfp['num_pedido'].astype(str) + " | Obra: " + dfp['obra_codigo'].astype(str)
            dels = st.selectbox("Seleccione el pedido exacto a borrar:", dfp['display_del'])
            if st.button("Eliminar Definitivamente", key="btn_elim_ped_bd"):
                idd = int(dels.split("ID: ")[1].split(" |")[0])
                conn=get_connection();c=conn.cursor()
                c.execute("DELETE FROM items_pedido WHERE pedido_id=%s",(idd,))
                c.execute("DELETE FROM pedidos WHERE id=%s",(idd,))
                conn.commit();conn.close();st.rerun()

                st.divider()
        st.markdown("### 🔓 Herramienta de Administrador: Reabrir Pedido")
        st.info("¿Cerraste un pedido por error? Ingresa el número de OT para devolverlo a estado 'En Proceso'.")
        
        col_r1, col_r2 = st.columns([1, 2])
        with col_r1:
            ot_reabrir = st.text_input("N° de Pedido (Ej: OT-109)").strip().upper()
            
        with col_r2:
            st.write("") # Espacio para alinear el botón
            st.write("")
            if st.button("Reabrir Pedido", type="primary", key="btn_reabrir_emergencia"):
                if ot_reabrir:
                    try:
                        conn_reabrir = get_connection()
                        c_reabrir = conn_reabrir.cursor()
                        
                        # Devolvemos el estado a 'En Proceso' o 'Pendiente' y borramos la fecha de término
                        c_reabrir.execute("""
                        UPDATE pedidos 
                        SET estado = 'Pendiente', fecha_termino = NULL 
                        WHERE num_pedido = %s
                    """, (ot_reabrir,))
                        
                        conn_reabrir.commit()
                        conn_reabrir.close()
                        
                        st.success(f"✅ ¡El pedido {ot_reabrir} ha sido reabierto exitosamente! Actualiza la página para ver los cambios.")
                    except Exception as e:
                        st.error(f"Error al intentar reabrir: {e}")
                else:
                    st.warning("Por favor, ingresa un número de pedido.")

# --- PESTAÑA 3: CONFIGURACIÓN Y MAESTROS ---
with tab3:
    st.header("⚙️ Configuración y Maestros")
    c1, c2 = st.columns(2)
    with c1: 
        st.markdown("##### 💰 Lista de Precios")
        st.dataframe(get_precios_df(), use_container_width=True, hide_index=True)
    with c2: 
        st.markdown("##### 🏗️ Obras, Contratos e Historial por Material")
        st.info("💡 Haz doble clic en las celdas para editar el Contrato, Adicionales o Kg Históricos por material y presiona Guardar.")
        
        conn = get_connection()
        try: df_obras = pd.read_sql("SELECT tf, ceco, nombre, kg_contrato, kg_adicionales, kg_historicos, kg_hist_galv, kg_hist_fe, kg_hist_inox FROM maestro_obras", conn)
        except: 
            df_obras = pd.read_sql("SELECT * FROM maestro_obras", conn)
            for col in ['kg_contrato', 'kg_adicionales', 'kg_hist_galv', 'kg_hist_fe', 'kg_hist_inox', 'kg_historicos']:
                if col not in df_obras.columns: df_obras[col] = 0.0
        conn.close()
        
        for col in ['kg_contrato', 'kg_adicionales', 'kg_hist_galv', 'kg_hist_fe', 'kg_hist_inox', 'kg_historicos']:
            df_obras[col] = pd.to_numeric(df_obras[col], errors='coerce').fillna(0.0)

        edited_obras = st.data_editor(
            df_obras,
            column_config={
                "tf": st.column_config.TextColumn("TF", disabled=True),
                "ceco": st.column_config.TextColumn("CECO", disabled=True),
                "nombre": st.column_config.TextColumn("Nombre", disabled=True),
                "kg_contrato": st.column_config.NumberColumn("Base Contrato", step=100.0, format="%.1f"),
                "kg_adicionales": st.column_config.NumberColumn("Adicionales", step=100.0, format="%.1f"),
                "kg_hist_galv": st.column_config.NumberColumn("Hist. Galv", step=10.0, format="%.1f"),
                "kg_hist_fe": st.column_config.NumberColumn("Hist. Fe", step=10.0, format="%.1f"),
                "kg_hist_inox": st.column_config.NumberColumn("Hist. Inox", step=10.0, format="%.1f"),
                "kg_historicos": None 
            },
            hide_index=True,
            use_container_width=True,
            key="editor_obras_contratos_mat"
        )
        
        if st.button("💾 Guardar Kilos (Contratos, Adicionales e Historial)", type="primary"):
            conn = get_connection(); c = conn.cursor()
            for _, row in edited_obras.iterrows():
                k_hist_antiguo = float(row.get('kg_historicos', 0.0))
                c.execute("UPDATE maestro_obras SET kg_contrato=%s, kg_adicionales=%s, kg_hist_galv=%s, kg_hist_fe=%s, kg_hist_inox=%s, kg_historicos=%s WHERE tf=%s", 
                          (float(row['kg_contrato']), float(row['kg_adicionales']), float(row['kg_hist_galv']), float(row['kg_hist_fe']), float(row['kg_hist_inox']), k_hist_antiguo, row['tf']))
            conn.commit(); conn.close()
            st.success("✅ ¡Kilos actualizados correctamente!")
            st.rerun()
    
    st.divider()
    st.subheader("🔐 Panel de Administración")
    pwd = st.text_input("Pass Admin", type="password")
    
    if pwd == PASS_ADMIN_GENERAL:
        c_up1, c_up2 = st.columns(2)
        with c_up1:
            st.markdown("##### Actualizar Precios (Carga Masiva)")
            up = st.file_uploader("Excel/CSV Precios", key="up_precios_file")
            if up and st.button("Cargar Precios", key="btn_carga_precio"):
                dfn = pd.read_csv(up) if up.name.endswith('.csv') else pd.read_excel(up)
                dfn.columns = dfn.columns.str.upper().str.strip()
                conn=get_connection(); c=conn.cursor(); c.execute("DELETE FROM lista_precios")
                for _,r in dfn.iterrows():
                    c.execute("INSERT INTO lista_precios (item, unidad, precio, material) VALUES (%s,%s,%s,%s)", (str(r['ITEM']), str(r.get('UN','kg')), r['PRECIO'], str(r.get('MATERIAL','Galvanizado'))))
                conn.commit(); conn.close(); st.success("Precios actualizados."); st.rerun()
        
        with c_up2:
            st.markdown("##### Actualizar Obras (Carga Masiva)")
            up_obras = st.file_uploader("Excel/CSV Obras (Col: TF, CECO, NOMBRE, KG_CONTRATO, KG_ADICIONALES)", key="up_obras_file")
            if up_obras and st.button("Cargar Obras", key="btn_carga_obras"):
                dfo = pd.read_csv(up_obras) if up_obras.name.endswith('.csv') else pd.read_excel(up_obras)
                dfo.columns = dfo.columns.str.upper().str.strip()
                conn=get_connection(); c=conn.cursor()
                c.execute("DELETE FROM maestro_obras")
                for _,r in dfo.iterrows():
                    tf_v = str(r.get('TF', '')).strip()
                    ceco_v = str(r.get('CECO', '')).strip()
                    nom_v = str(r.get('NOMBRE', r.get('OBRA', ''))).strip()
                    kg_v = float(r.get('KG_CONTRATO', 0.0))
                    kg_a = float(r.get('KG_ADICIONALES', 0.0))
                    c.execute("INSERT INTO maestro_obras (tf, ceco, nombre, kg_contrato, kg_adicionales) VALUES (%s,%s,%s,%s,%s)", (tf_v, ceco_v, nom_v, kg_v, kg_a))
                conn.commit(); conn.close(); st.success("Obras actualizadas."); st.rerun()
        st.divider()
        st.markdown("##### 💰 Gestión Manual de Precios")
        col_pr1, col_pr2 = st.columns(2)

        with col_pr1:
            with st.form("form_nuevo_precio"):
                st.caption("Añadir un solo precio nuevo")
                n_item = st.text_input("Nombre del Ítem (Ej: DUCTO RECTO)")
                
                c1_f, c2_f = st.columns(2)
                with c1_f:
                    opcion_mat = st.selectbox("Material", ["Galvanizado", "Pieza Especial", "FE", "INOX", "Otro"])
                    if opcion_mat == "Otro":
                        n_mat = st.text_input("Escribir Material (Ej: Aluminio)")
                    else:
                        n_mat = opcion_mat
                with c2_f: 
                    n_uni = st.selectbox("Unidad", ["kg", "un", "m2", "ml"])
                
                n_prec = st.number_input("Precio ($)", min_value=0, step=100)

                if st.form_submit_button("Guardar Precio"):
                    if n_item.strip():
                        try:
                            conn=get_connection(); c=conn.cursor()
                            c.execute("INSERT INTO lista_precios (item, unidad, precio, material) VALUES (%s,%s,%s,%s)", (n_item.strip(), n_uni, n_prec, n_mat))
                            conn.commit(); conn.close()
                            st.success("Precio Guardado.")
                            st.rerun()
                        except Exception as e:
                            st.error(e)
                    else:
                        st.warning("El nombre del ítem es obligatorio.")

        with col_pr2:
            conn = get_connection()
            try: df_pre = pd.read_sql("SELECT id as id_bd, item, material, precio FROM lista_precios", conn)
            except: df_pre = pd.DataFrame()
            conn.close()
            if not df_pre.empty:
                df_pre['display'] = df_pre['id_bd'].astype(str) + " - " + df_pre['item'] + " (" + df_pre['material'] + ") $" + df_pre['precio'].astype(str)
                del_pre = st.selectbox("Eliminar Precio", df_pre['display'])
                if st.button("Eliminar Precio", key="btn_elim_precio"):
                    rowid_del = del_pre.split(" - ")[0].strip()
                    conn=get_connection(); c=conn.cursor(); c.execute("DELETE FROM lista_precios WHERE id=%s", (int(rowid_del),)); conn.commit(); conn.close(); st.rerun()
            else:
                st.info("No hay precios registrados.")

        st.divider()
        st.markdown("##### 🏗️ Gestión Manual de Obras")
        col_ob1, col_ob2 = st.columns(2)

        with col_ob1:
            with st.form("form_nueva_obra"):
                st.caption("Añadir una sola obra nueva")
                n_tf = st.text_input("Código TF (Ej: 13655)")
                n_ceco = st.text_input("CECO (Ej: 2-11-063)")
                n_nom = st.text_input("Nombre de la Obra")
                if st.form_submit_button("Guardar Obra"):
                    if n_tf and n_nom:
                        try:
                            conn=get_connection(); c=conn.cursor()
                            
                            # 🚀 TRUCO: Calculamos el próximo ID manualmente para evitar el error
                            c.execute("SELECT COALESCE(MAX(id), 0) + 1 FROM maestro_obras")
                            nuevo_id = int(c.fetchone()[0])
                            
                            # Insertamos enviando el ID generado
                            c.execute("INSERT INTO maestro_obras (id, tf, ceco, nombre) VALUES (%s, %s, %s, %s)", (nuevo_id, n_tf.strip(), n_ceco.strip(), n_nom.strip()))
                            
                            conn.commit(); conn.close(); st.success("Guardado."); st.rerun()
                        except Exception as e: st.error(e)
                    else:
                        st.warning("El TF y el Nombre son obligatorios.")

        with col_ob2:
            conn = get_connection()
            try: df_obr = pd.read_sql("SELECT tf, ceco, nombre FROM maestro_obras", conn)
            except: df_obr = pd.DataFrame()
            conn.close()
            if not df_obr.empty:
                del_obra = st.selectbox("Eliminar Obra", df_obr['tf'].astype(str) + " - " + df_obr['nombre'].astype(str))
                if st.button("Eliminar Obra", key="btn_elim_obra"):
                    tf_del = del_obra.split(" - ")[0].strip()
                    conn=get_connection(); c=conn.cursor(); c.execute("DELETE FROM maestro_obras WHERE tf=%s", (tf_del,)); conn.commit(); conn.close(); st.rerun()

        st.divider()
        st.markdown("##### 📧 Directorio de Solicitantes (Correos Automáticos)")
        col_dir1, col_dir2 = st.columns(2)

        with col_dir1:
            with st.form("form_nuevo_correo"):
                n_sol = st.text_input("Nombre del Solicitante (Exacto al Excel)")
                c_sol = st.text_input("Correo Electrónico")
                if st.form_submit_button("Guardar Contacto"):
                    if n_sol and c_sol:
                        try:
                            conn=get_connection(); c=conn.cursor()
                            
                            # 1. Python busca si el solicitante ya existe en la base de datos
                            c.execute("SELECT id FROM directorio_solicitantes WHERE nombre = %s", (n_sol.strip(),))
                            resultado = c.fetchone()
                            
                            if resultado:
                                # Si existe, tomamos su ID y solo le actualizamos el correo
                                id_existente = resultado[0]
                                c.execute("UPDATE directorio_solicitantes SET correo = %s WHERE id = %s", (c_sol.strip(), id_existente))
                            else:
                                # Si NO existe, calculamos el nuevo ID mágico y lo insertamos
                                c.execute("SELECT COALESCE(MAX(id), 0) + 1 FROM directorio_solicitantes")
                                nuevo_id_sol = int(c.fetchone()[0])
                                c.execute("INSERT INTO directorio_solicitantes (id, nombre, correo) VALUES (%s, %s, %s)", (nuevo_id_sol, n_sol.strip(), c_sol.strip()))
                            
                            conn.commit(); conn.close(); st.success("Guardado."); st.rerun()
                        except Exception as e: 
                            st.error(e)

        with col_dir2:
            conn = get_connection()
            try: df_dir = pd.read_sql("SELECT nombre, correo FROM directorio_solicitantes", conn)
            except: df_dir = pd.DataFrame()
            conn.close()
            st.dataframe(df_dir, use_container_width=True)
            if not df_dir.empty:
                del_nom = st.selectbox("Eliminar Contacto", df_dir['nombre'])
                if st.button("Eliminar Contacto", key="btn_elim_cont_bd"):
                    conn=get_connection(); c=conn.cursor(); c.execute("DELETE FROM directorio_solicitantes WHERE nombre=%s", (del_nom,)); conn.commit(); conn.close(); st.rerun()
with tab4:
    st.header("📊 Informe Detallado para Carátula EDP")
    conn = get_connection()
    df_all_ped = pd.read_sql("SELECT * FROM pedidos", conn)
    df_all_items = pd.read_sql("SELECT * FROM items_pedido", conn)
    conn.close()
    
    if not df_all_ped.empty:
        df_all_ped['fecha_termino'] = pd.to_datetime(df_all_ped['fecha_termino'], format='mixed', errors='coerce')
        c1, c2 = st.columns(2)
        hoy = datetime.now()
        if hoy.day <= 20: 
            f_fin = date(hoy.year, hoy.month, 20); f_ini = (date(hoy.year, hoy.month, 1) - timedelta(days=1)).replace(day=21)
        else: 
            f_ini = date(hoy.year, hoy.month, 21); next_m = hoy.month+1 if hoy.month<12 else 1; next_y = hoy.year if hoy.month<12 else hoy.year+1; f_fin = date(next_y, next_m, 20)
        
        sd = c1.date_input("Inicio Periodo", value=f_ini); ed = c2.date_input("Fin Periodo", value=f_fin)
        
        # 1. 🔍 BUSCADOR DE PARCIALIDADES EN LA NUBE PARA EL PERIODO SELECCIONADO
        conn = get_connection()
        try:
            df_parciales_periodo = pd.read_sql(f"""
                SELECT pedido_id, SUM(kilos) as kg_parcial_periodo 
                FROM entregas_parciales 
                WHERE fecha >= '{sd}' AND fecha <= '{ed} 23:59:59' 
                GROUP BY pedido_id
            """, conn)
        except:
            df_parciales_periodo = pd.DataFrame(columns=['pedido_id', 'kg_parcial_periodo'])
        conn.close()

        # 2. 🎛️ FILTRADO EXTENDIDO: Traer Terminados del periodo O Pedidos con movimiento de camiones
        df_all_ped['fecha_termino'] = pd.to_datetime(df_all_ped['fecha_termino'], format='mixed', errors='coerce')
        
        mask_terminados = (df_all_ped['estado'] == 'Terminado') & (df_all_ped['fecha_termino'] >= pd.Timestamp(sd)) & (df_all_ped['fecha_termino'] <= pd.Timestamp(ed))
        mask_parciales = df_all_ped['id'].isin(df_parciales_periodo['pedido_id'].tolist())
        
        # Unimos ambos mundos para que nada se quede fuera de la Carátula EDP
        df_f = df_all_ped[mask_terminados | mask_parciales].copy() 
        
        # 3. ⚖️ ASIGNACIÓN MATEMÁTICA DE KILOS REALES PARA ESTE MES
        if not df_f.empty:
            df_f = df_f.merge(df_parciales_periodo, left_on='id', right_on='pedido_id', how='left')
            df_f['kg_parcial_periodo'] = df_f['kg_parcial_periodo'].fillna(0.0)
            
            def calcular_kg_real_edp(row):
                # Si el pedido se cerró por completo este mes, su peso real es el de cierre final
                if row['estado'] == 'Terminado' and pd.Timestamp(sd) <= row['fecha_termino'] <= pd.Timestamp(ed):
                    return float(row['kg_reales'])
                # Si sigue pendiente, su peso real para este periodo es estrictamente lo que despachó el camión
                else:
                    return float(row['kg_parcial_periodo'])
            
            df_f['kg_reales'] = df_f.apply(calcular_kg_real_edp, axis=1)

            # 🧹 LÍNEA NUEVA: Borramos el pedido_id sobrante para evitar el conflicto de sufijos
            df_f = df_f.drop(columns=['pedido_id'], errors='ignore')

            st.markdown("### 🔍 Filtros Adicionales")
            cf1, cf2, cf3, cf4 = st.columns(4)
            
            df_f['quien_envia'] = df_f['quien_envia'].fillna("Desconocido")
            df_f['fuente'] = df_f['fuente'].fillna("General")

            lista_obras = ["Todas"] + sorted(df_f['obra_codigo'].unique().tolist())
            lista_solic = ["Todos"] + sorted(df_f['quien_envia'].unique().tolist())
            lista_fuent = ["Todas"] + sorted(df_f['fuente'].unique().tolist())

            with cf1: f_obra = st.selectbox("Obra", lista_obras)
            with cf2: f_num = st.text_input("N° Pedido (Vacío para todos)")
            with cf3: f_solic = st.selectbox("Solicitante", lista_solic)
            with cf4: f_fuent = st.selectbox("Fuente", lista_fuent)

            if f_obra != "Todas": df_f = df_f[df_f['obra_codigo'] == f_obra]
            if f_num.strip(): df_f = df_f[df_f['num_pedido'].astype(str).str.contains(f_num.strip())]
            if f_solic != "Todos": df_f = df_f[df_f['quien_envia'] == f_solic]
            if f_fuent != "Todas": df_f = df_f[df_f['fuente'] == f_fuent]

            st.write(f"**Pedidos encontrados en el periodo y filtros:** {len(df_f)}")
            
            t_kg_est = df_f['kg_estimados'].sum()
            t_kg_real = df_f['kg_reales'].sum()
            t_m2 = df_f['m2_totales'].sum()
            
            col_t1, col_t2, col_t3 = st.columns(3)
            col_t1.metric("⚖️ Total Kg Estimados", f"{t_kg_est:,.1f} Kg")
            col_t2.metric("⚖️ Total Kg Reales", f"{t_kg_real:,.1f} Kg")
            col_t3.metric("🧊 Total M2", f"{t_m2:,.2f} M2")
            st.markdown("<br>", unsafe_allow_html=True)
            
            with st.expander("👁️ Ver detalle de pedidos filtrados (Auditoría: Kilos y M2)"):
                st.dataframe(df_f[['num_pedido', 'obra_codigo', 'quien_envia', 'fuente', 'kg_estimados', 'kg_reales', 'm2_totales']], hide_index=True)

            if not df_f.empty:
                df_full = pd.merge(df_all_items, df_f, left_on='pedido_id', right_on='id', suffixes=('_item', '_ped'))
                def clasificar(row):
                    m = str(row['material']).upper(); u = str(row['unidad_cobro']).lower()
                    if "PIEZA ESPECIAL" in m or u=='un': return "GALV_ESP"
                    if "FE" in m: return "FE"
                    if "INOX" in m: return "INOX"
                    return "GALV"
                df_full['TIPO_EDP'] = df_full.apply(clasificar, axis=1)
                
                df_ajustado = pd.DataFrame()
                for pid in df_full['pedido_id'].unique():
                    df_p = df_full[df_full['pedido_id'] == pid].copy()
                    kg_r = df_p.iloc[0]['kg_reales']; kg_e = df_p.iloc[0]['kg_estimados']
                    # if kg_r < 1: kg_r = kg_e
                    factor = kg_r / kg_e if kg_r > 0 and kg_e > 0 else 0.0
                    mask_un = df_p['unidad_cobro'].str.lower() == 'un'
                    df_p.loc[~mask_un, 'peso_total'] *= factor
                    df_p.loc[~mask_un, 'total_linea'] *= factor
                    df_ajustado = pd.concat([df_ajustado, df_p])
        res = []
    # =========================================================
        # 📊 TABLA EDP LISTA PARA EXCEL (Orden Estricto)
        # =========================================================
        try: df_ajustado
        except NameError: df_ajustado = pd.DataFrame()
        if not df_ajustado.empty:
            st.markdown("---")
            st.markdown("### 📑 Tabla de Datos Consolidados (Lista para Excel)")
            st.info("💡 Haz clic en la primera celda del CECO, arrastra hasta el último valor a la derecha, presiona **Ctrl+C** y pega en tu planilla.")
            
            # 1. Asegurar columnas clave de forma robusta
            col_ceco = 'ceco' if 'ceco' in df_ajustado.columns else ('centro de costo' if 'centro de costo' in df_ajustado.columns else None)
            col_obra = 'obra_codigo' if 'obra_codigo' in df_ajustado.columns else ('obra' if 'obra' in df_ajustado.columns else None)
            
            if not col_ceco: df_ajustado['ceco'] = "S/C"; col_ceco = 'ceco'
            if not col_obra: df_ajustado['obra_codigo'] = "S/O"; col_obra = 'obra_codigo'
            
            df_ajustado[col_ceco] = df_ajustado[col_ceco].fillna("S/C")
            df_ajustado[col_obra] = df_ajustado[col_obra].fillna("S/O")
            
            # 2. Agrupar y calcular sumas
            res_edp = []
            for (val_ceco, val_obra), g in df_ajustado.groupby([col_ceco, col_obra]):
                res_edp.append({
                    "CECO": val_ceco,
                    "OBRA": val_obra,
                    "GALVANIZADO KG": round(g[g['TIPO_EDP'] == 'GALV']['peso_total'].sum(), 1) if not g[g['TIPO_EDP'] == 'GALV'].empty else 0,
                    "GALVANIZADO VALOR $": round(g[g['TIPO_EDP'] == 'GALV']['total_linea'].sum(), 0) if not g[g['TIPO_EDP'] == 'GALV'].empty else 0,
                    "FE KG": round(g[g['TIPO_EDP'] == 'FE']['peso_total'].sum(), 1) if not g[g['TIPO_EDP'] == 'FE'].empty else 0,
                    "FE VALOR $": round(g[g['TIPO_EDP'] == 'FE']['total_linea'].sum(), 0) if not g[g['TIPO_EDP'] == 'FE'].empty else 0,
                    "INOX KG": round(g[g['TIPO_EDP'] == 'INOX']['peso_total'].sum(), 1) if not g[g['TIPO_EDP'] == 'INOX'].empty else 0,
                    "INOX VALOR $": round(g[g['TIPO_EDP'] == 'INOX']['total_linea'].sum(), 0) if not g[g['TIPO_EDP'] == 'INOX'].empty else 0,
                    "GALVANIZADO ESPECIAL KG": round(g[g['TIPO_EDP'] == 'GALV_ESP']['peso_total'].sum(), 1) if not g[g['TIPO_EDP'] == 'GALV_ESP'].empty else 0,
                    "GALVANIZADO ESPECIAL VALOR $": round(g[g['TIPO_EDP'] == 'GALV_ESP']['total_linea'].sum(), 0) if not g[g['TIPO_EDP'] == 'GALV_ESP'].empty else 0,
                })
            
            # 3. Forzar el orden exacto para Excel y limpiar ceros
            if res_edp:
                df_excel = pd.DataFrame(res_edp)
                
                # ¡LA MAGIA DEL ORDEN!
                orden_estricto = [
                    "CECO", "OBRA", 
                    "GALVANIZADO KG", "GALVANIZADO VALOR $", 
                    "FE KG", "FE VALOR $", 
                    "INOX KG", "INOX VALOR $", 
                    "GALVANIZADO ESPECIAL KG", "GALVANIZADO ESPECIAL VALOR $"
                ]
                
                # Seguro extra: Si por algún motivo falta una columna, la crea vacía para no dar error
                for col_name in orden_estricto:
                    if col_name not in df_excel.columns:
                        df_excel[col_name] = 0
                        
                df_excel = df_excel[orden_estricto]
                
                # Borramos los ceros para dejar las celdas en blanco como en tu imagen
                df_excel = df_excel.replace(0, "")
                
                # Mostramos la tabla
                st.dataframe(df_excel, use_container_width=True, hide_index=True)
        else:
            # 🚨 SI ALGO FALLA, ESTO TE AVISARÁ POR PANTALLA EN LUGAR DE QUEDAR EN BLANCO
            st.warning("⚠️ El sistema intentó procesar la tabla, pero no encontró piezas compatibles para generar el EDP.")
                            
        st.divider()
        st.markdown("### 🧊 Calculadora de Bono por Aislación Interior")
        st.info("Marque manualmente en la columna 'Aplica Bono' los pedidos que llevan aislación interior.")
                    
        df_bono = df_f[['num_pedido', 'obra_codigo', 'quien_envia', 'm2_totales']].copy()
        df_bono['Aplica Bono'] = False 
                    
        edited_bono = st.data_editor(
            df_bono,
            column_config={
                "Aplica Bono": st.column_config.CheckboxColumn("Aplica Bono", default=False),
                "num_pedido": "N° Pedido",
                "obra_codigo": "Obra",
                "quien_envia": "Solicitante",
                "m2_totales": "M2 Totales"
            },
            disabled=["num_pedido", "obra_codigo", "quien_envia", "m2_totales"],
            hide_index=True,
            use_container_width=True,
            key="editor_bono_aislacion"
        )
                    
        m2_seleccionados = edited_bono[edited_bono['Aplica Bono'] == True]['m2_totales'].sum()
        monto_bono_aislacion = m2_seleccionados * 500
                    
        if m2_seleccionados > 0:
            st.success(f"**Total M2 con Aislación Seleccionados:** {m2_seleccionados:,.2f} M2")
            st.markdown(f"#### 💰 Bono Total Aislación (a repartir): $ {monto_bono_aislacion:,.0f}")
        else:
            st.caption("No hay M2 seleccionados. Marque la casilla correspondiente para calcular el monto.")

    else:
        st.warning("No se encontraron pedidos con los filtros seleccionados.")
# ==========================================
        # 📊 GENERADOR DE TABLA PARA EXCEL (EDP)
        # ==========================================
        st.markdown("---")
        st.subheader("📑 Generador de Tabla Formato Excel")
        st.info("💡 Haz clic aquí para generar la tabla agrupada por CECO y Obra lista para copiar.")
        
        if st.button("Generar Tabla EDP Excel", type="primary", key="btn_generar_edp_excel"):
            try:
                conn_edp = get_connection()
                df_p_excel = pd.read_sql("SELECT id, ceco, obra_codigo FROM pedidos", conn_edp)
                df_i_excel = pd.read_sql("SELECT pedido_id, material, peso_total, total_linea FROM items_pedido", conn_edp)
                conn_edp.close()
                
                if not df_p_excel.empty and not df_i_excel.empty:
                    df_mix = pd.merge(df_i_excel, df_p_excel, left_on="pedido_id", right_on="id", how="left")
                    df_mix['ceco'] = df_mix['ceco'].fillna("S/C")
                    df_mix['obra_codigo'] = df_mix['obra_codigo'].fillna("S/O")
                    
                    def clasificar_mat(m):
                        m_str = str(m).upper()
                        if 'ESP' in m_str: return 'GALV_ESP'
                        elif 'GALV' in m_str: return 'GALV'
                        elif 'FE' in m_str or 'FIERRO' in m_str: return 'FE'
                        elif 'INOX' in m_str: return 'INOX'
                        return 'OTROS'
                        
                    df_mix['TIPO_EDP'] = df_mix['material'].apply(clasificar_mat)
                    
                    res_edp = []
                    for (ceco, obra), g in df_mix.groupby(['ceco', 'obra_codigo']):
                        res_edp.append({
                            "CECO": ceco,
                            "OBRA": obra,
                            "GALVANIZADO KG": round(g[g['TIPO_EDP'] == 'GALV']['peso_total'].sum(), 1) if not g[g['TIPO_EDP'] == 'GALV'].empty else 0,
                            "GALVANIZADO VALOR $": round(g[g['TIPO_EDP'] == 'GALV']['total_linea'].sum(), 0) if not g[g['TIPO_EDP'] == 'GALV'].empty else 0,
                            "FE KG": round(g[g['TIPO_EDP'] == 'FE']['peso_total'].sum(), 1) if not g[g['TIPO_EDP'] == 'FE'].empty else 0,
                            "FE VALOR $": round(g[g['TIPO_EDP'] == 'FE']['total_linea'].sum(), 0) if not g[g['TIPO_EDP'] == 'FE'].empty else 0,
                            "INOX KG": round(g[g['TIPO_EDP'] == 'INOX']['peso_total'].sum(), 1) if not g[g['TIPO_EDP'] == 'INOX'].empty else 0,
                            "INOX VALOR $": round(g[g['TIPO_EDP'] == 'INOX']['total_linea'].sum(), 0) if not g[g['TIPO_EDP'] == 'INOX'].empty else 0,
                            "GALVANIZADO ESPECIAL KG": round(g[g['TIPO_EDP'] == 'GALV_ESP']['peso_total'].sum(), 1) if not g[g['TIPO_EDP'] == 'GALV_ESP'].empty else 0,
                            "GALVANIZADO ESPECIAL VALOR $": round(g[g['TIPO_EDP'] == 'GALV_ESP']['total_linea'].sum(), 0) if not g[g['TIPO_EDP'] == 'GALV_ESP'].empty else 0,
                        })
                        
                    df_final = pd.DataFrame(res_edp)
                    # Convertimos los ceros en espacios en blanco para imitar tu Excel
                    df_final = df_final.replace(0, "")
                    st.dataframe(df_final, hide_index=True, use_container_width=True)
                    
                else:
                    st.warning("No hay datos para generar el EDP.")
            except Exception as e:
                st.error(f"Error: {e}")



with tab5:
    st.header("📈 Dashboard de Producción")
    conn = get_connection()
    df_all_ped = pd.read_sql("SELECT * FROM pedidos", conn)
    df_all_items = pd.read_sql("SELECT * FROM items_pedido", conn)
    conn.close()

    df_all_ped.columns = [str(c).lower().strip() for c in df_all_ped.columns]
    df_all_items.columns = [str(c).lower().strip() for c in df_all_items.columns]

    if 'num_pedido' in df_all_ped.columns:
        df_all_ped['num_pedido'] = df_all_ped['num_pedido'].astype(str).str.strip().str.upper()
    if 'num_pedido' in df_all_items.columns:
        df_all_items['num_pedido'] = df_all_items['num_pedido'].astype(str).str.strip().str.upper()
    
    if not df_all_ped.empty:
        c1, c2, c3 = st.columns(3)
        c1.metric("Total Pedidos", len(df_all_ped))
        c2.metric("Pendientes", len(df_all_ped[df_all_ped['estado']=='Pendiente']))
        c3.metric("Kilos Estimados Totales", f"{df_all_ped['kg_estimados'].sum():,.1f} Kg")
        st.divider()
        
        g1, g2 = st.columns(2)
        with g1:
            st.subheader("⚖️ Kilos por Obra (Top 10)")
            df_g = df_all_ped.groupby('obra_codigo')['kg_estimados'].sum().sort_values(ascending=False).head(10)
            st.bar_chart(df_g)
        with g2:
            st.subheader("🏗️ Estado de Pedidos (Por Kilos)")
            counts_kg = df_all_ped.groupby('estado')['kg_estimados'].sum()
            if not counts_kg.empty and counts_kg.sum() > 0:
                fig, ax = plt.subplots(figsize=(5,5))
                ax.pie(counts_kg, labels=counts_kg.index, autopct='%1.1f%%', colors=['#ff9999','#66b3ff'])
                st.pyplot(fig)
            else:
                st.info("No hay kilos registrados.")
        st.divider()
        
        st.subheader("📅 Producción por Fecha (Recepción)")
        df_all_ped['fecha_recepcion'] = pd.to_datetime(df_all_ped['fecha_recepcion'], format='mixed', errors='coerce').dt.date
        df_t = df_all_ped.groupby('fecha_recepcion')['kg_estimados'].sum()
        st.line_chart(df_t)
        
        st.divider()
# -------------------------------------------------------------------------
        # 📊 1. NUEVA SECCIÓN: DESGLOSE HISTÓRICO TOTAL POR TIPO DE PRODUCTO
        # -------------------------------------------------------------------------
        df_term = df_all_ped[df_all_ped['estado'] == 'Terminado'].copy()

        if not df_term.empty and not df_all_items.empty:
            df_mats = pd.merge(df_all_items, df_term, left_on='pedido_id', right_on='id', suffixes=('_item', '_ped'))

            def clasificar_tipo_producto(row):
                m = str(row.get('material', '')).upper()
                u = str(row.get('unidad_cobro', '')).lower()
                if "PIEZA ESPECIAL" in m or u == 'un': return "Galvanizado Esp."
                if "FE" in m or "NEGRO" in m: return "Fierro Negro (Fe)"
                if "INOX" in m: return "Acero Inox"
                return "Galvanizado Base"

            df_mats['tipo_producto'] = df_mats.apply(clasificar_tipo_producto, axis=1)

            # Prorrateo dinámico para el resumen global
            df_mats_res = pd.DataFrame()
            for pid in df_mats['pedido_id'].unique():
                df_p = df_mats[df_mats['pedido_id'] == pid].copy()
                kg_r = df_p.iloc[0]['kg_reales']
                kg_e = df_p.iloc[0]['kg_estimados']
                if kg_r < 1: kg_r = kg_e
                factor = kg_r / kg_e if kg_r > 0 and kg_e > 0 else 1.0
                mask_un = df_p['unidad_cobro'].str.lower() == 'un'
                df_p.loc[~mask_un, 'peso_total'] *= factor
                df_mats_res = pd.concat([df_mats_res, df_p])

            if not df_mats_res.empty:
                df_g_mat = df_mats_res.groupby('tipo_producto')['peso_total'].sum()

                st.markdown("---")
                st.subheader("📦 Kilos Históricos Fabricados por Tipo de Producto")
                st.caption("Métricas consolidadas del taller distribuidas proporcionalmente por material.")

                cm1, cm2, cm3, cm4 = st.columns(4)
                cm1.metric("Galvanizado Base", f"{df_g_mat.get('Galvanizado Base', 0.0):,.1f} Kg")
                cm2.metric("Galvanizado Esp.", f"{df_g_mat.get('Galvanizado Esp.', 0.0):,.1f} Kg")
                cm3.metric("Fierro Negro (Fe)", f"{df_g_mat.get('Fierro Negro (Fe)', 0.0):,.1f} Kg")
                cm4.metric("Acero Inox", f"{df_g_mat.get('Acero Inox', 0.0):,.1f} Kg")

                st.bar_chart(df_g_mat)
            else:
                st.info("No hay desglose de materiales disponible.")

        # -------------------------------------------------------------------------
        # 📊 2. SECCIÓN ORIGINAL: AVANCE Y SALDO DE CONTRATOS POR OBRA
        # -------------------------------------------------------------------------
        def clasificar_contrato(row):
            m = str(row['material']).upper()
            if "FE" in m or "FIERRO" in m: return "FE"
            if "INOX" in m: return "INOX"
            return "GALV"

        reales_mat = pd.DataFrame()

        if not df_term.empty and not df_all_items.empty:
            df_full_dash = pd.merge(df_all_items, df_term, left_on='pedido_id', right_on='id', suffixes=('_item', '_ped'))
            df_full_dash['TIPO_MAT'] = df_full_dash.apply(clasificar_contrato, axis=1)

            df_full_dash['factor'] = np.where(
                (df_full_dash['kg_reales'] > 0) & (df_full_dash['kg_estimados'] > 0),
                df_full_dash['kg_reales'] / df_full_dash['kg_estimados'],
                1.0
            )
            df_full_dash['peso_ajustado'] = df_full_dash['peso_total'] * df_full_dash['factor']
            reales_mat = df_full_dash.groupby(['obra_codigo', 'TIPO_MAT'])['peso_ajustado'].sum().unstack(fill_value=0).reset_index()

        conn = get_connection()
        try:
            df_obras_contrato = pd.read_sql("SELECT nombre as obra_codigo, kg_contrato, kg_adicionales, kg_historicos, kg_hist_galv, kg_hist_fe, kg_hist_inox FROM maestro_obras", conn)
        except:
            df_obras_contrato = pd.DataFrame()
        conn.close()

        if not df_obras_contrato.empty:
            if not reales_mat.empty:
                df_merge = pd.merge(df_obras_contrato, reales_mat, on='obra_codigo', how='left').fillna(0)
            else:
                df_merge = df_obras_contrato.copy()

            for c in ['GALV', 'FE', 'INOX']:
                if c not in df_merge.columns: df_merge[c] = 0.0
            for c in ['kg_historicos', 'kg_hist_galv', 'kg_hist_fe', 'kg_hist_inox', 'kg_contrato', 'kg_adicionales']:
                if c not in df_merge.columns: df_merge[c] = 0.0
                else: df_merge[c] = pd.to_numeric(df_merge[c], errors='coerce').fillna(0.0)

            df_merge['Galvanizado Total'] = df_merge['GALV'] + df_merge['kg_hist_galv'] + df_merge['kg_historicos']
            df_merge['Fierro (FE)'] = df_merge['FE'] + df_merge['kg_hist_fe']
            df_merge['Acero Inox'] = df_merge['INOX'] + df_merge['kg_hist_inox']

            st.markdown("---")
            st.subheader("📊 Avance y Saldo de Contratos (SOLO GALVANIZADO)")
            st.caption("Visualiza el total del contrato, lo que ya se fabricó y **el saldo que va restando**.")

            df_general = df_merge[(df_merge['kg_contrato'] > 0) | (df_merge['Galvanizado Total'] > 0)].copy()

            if not df_general.empty:
                df_general['Total Contratado'] = df_general['kg_contrato'] + df_general['kg_adicionales']
                df_general['Saldo Restante'] = df_general['Total Contratado'] - df_general['Galvanizado Total']

                df_plot_general = df_general[['obra_codigo', 'Total Contratado', 'Galvanizado Total', 'Saldo Restante']].copy()
                df_plot_general.rename(columns={
                    'Total Contratado': '1. Total Contrato',
                    'Galvanizado Total': '2. Ya Fabricado',
                    'Saldo Restante': '3. Saldo Restante'
                }, inplace=True)

                df_melt = df_plot_general.melt('obra_codigo', var_name='Categoría', value_name='Kilos')
                df_melt_labels = df_melt[df_melt['Kilos'] != 0]

                color_scale_avance = alt.Scale(
                    domain=['1. Total Contrato', '2. Ya Fabricado', '3. Saldo Restante'],
                    range=['#2980b9', '#e67e22', '#27ae60']
                )

                base = alt.Chart(df_melt).encode(
                    x=alt.X('obra_codigo:N', title='Obra', axis=alt.Axis(labelAngle=-45)),
                    y=alt.Y('Kilos:Q', title='Kg'),
                    color=alt.Color('Categoría:N', scale=color_scale_avance, legend=alt.Legend(title="", orient='top')),
                    xOffset='Categoría:N'
                )
                bars = base.mark_bar()
                
                # Etiqueta de texto reconstruida para evitar errores
                text = alt.Chart(df_melt_labels).mark_text(
                    align='center', baseline='bottom', dy=-5, fontSize=11, fontWeight='bold'
                ).encode(
                    x=alt.X('obra_codigo:N'),
                    y=alt.Y('Kilos:Q'),
                    text=alt.Text('Kilos:Q', format='.1f'),
                    color=alt.value('black'),
                    xOffset='Categoría:N'
                )
                
                # Renderizado final del gráfico original
                st.altair_chart(bars + text, use_container_width=True)

        # -------------------------------------------------------------------------
        # 📊 3. NUEVA SECCIÓN: KPI DE ENTREGAS A TIEMPO Y DEMORA EN RETIRO
        # -------------------------------------------------------------------------
        st.markdown("---")
        st.subheader("⏱️ Análisis Detallado de Entregas por Pedido")

        # 1. Preparar las columnas de fechas en el DataFrame principal
        for col_fecha in ['fecha_limite', 'fecha_termino', 'fecha_despacho']:
            if col_fecha in df_all_ped.columns:
                df_all_ped[col_fecha] = pd.to_datetime(df_all_ped[col_fecha], errors='coerce').dt.date

        # 2. KPI: Entregas a Tiempo (Evaluar entregas reales)
        df_terminados_kpi = df_all_ped[df_all_ped['estado'] == 'Terminado'].copy()
        
        if not df_terminados_kpi.empty:
            # Excluimos del cálculo los cierres parciales de 0 kg
            df_kpi_evaluacion = df_terminados_kpi[df_terminados_kpi['kg_reales'] > 0].copy()

            if not df_kpi_evaluacion.empty:
                import pandas as pd
                import numpy as np
                import plotly.express as px

                # Restauramos matemáticamente las fechas límite perdidas
                def calcular_limite_auxiliar(row):
                    if pd.notnull(row.get('fecha_limite')):
                        return row['fecha_limite']
                    elif pd.notnull(row.get('fecha_recepcion')):
                        dias_habiles = pd.bdate_range(start=row['fecha_recepcion'], periods=6)
                        return dias_habiles[-1].date()
                    return None

                df_kpi_evaluacion['fecha_limite_kpi'] = df_kpi_evaluacion.apply(calcular_limite_auxiliar, axis=1)

                # Determinamos si fue A Tiempo o Atrasado usando la nueva fecha límite
                df_kpi_evaluacion['Entrega'] = df_kpi_evaluacion.apply(
                    lambda row: 'A Tiempo' if pd.notnull(row.get('fecha_termino')) and pd.notnull(row.get('fecha_limite_kpi')) and row['fecha_termino'] <= row['fecha_limite_kpi'] else 'Atrasado', 
                    axis=1
                )
                
                # --- 3. DIBUJAR LA INTERFAZ: FILTROS EN CASCADA ---
                col_filtro1, col_filtro2 = st.columns(2)
                
                with col_filtro1:
                    lista_obras = ["Todas las Obras"] + list(df_kpi_evaluacion['obra_codigo'].unique())
                    filtro_obra = st.selectbox("1. Filtrar por Obra:", lista_obras, key="filtro_obra_detalle")
                
                # Filtramos el dataframe inicial basado en la obra seleccionada
                if filtro_obra != "Todas las Obras":
                    df_filtrado_obra = df_kpi_evaluacion[df_kpi_evaluacion['obra_codigo'] == filtro_obra].copy()
                else:
                    df_filtrado_obra = df_kpi_evaluacion.copy()

                with col_filtro2:
                    df_filtrado_obra['opcion_pedido'] = df_filtrado_obra['num_pedido'].astype(str) + " (" + df_filtrado_obra['Entrega'] + ")"
                    lista_pedidos = ["Todos los Pedidos de la selección"] + list(df_filtrado_obra['opcion_pedido'].unique())
                    filtro_pedido = st.selectbox("2. Filtrar por Pedido Específico:", lista_pedidos, key="filtro_pedido_detalle")
                
                # Aplicamos el filtro de pedido si se seleccionó uno
                if filtro_pedido != "Todos los Pedidos de la selección":
                    num_ot_seleccionada = filtro_pedido.split(" ")[0] 
                    df_final = df_filtrado_obra[df_filtrado_obra['num_pedido'] == num_ot_seleccionada]
                else:
                    df_final = df_filtrado_obra

                st.markdown("---")
                
                # --- 4. RENDERIZAR GRÁFICOS COMPLEMENTARIOS ---
                col_graf1, col_graf2 = st.columns([1, 1.5])
                
                # GRÁFICO 1: TORTA DE DESEMPEÑO (General o por Obra)
                with col_graf1:
                    st.markdown(f"##### 🎯 Desempeño: {filtro_obra if filtro_obra != 'Todas las Obras' else 'Global'}")
                    if not df_filtrado_obra.empty:
                        # Nota: La torta siempre muestra el resumen de la OBRA (ignorando el filtro de pedido individual)
                        df_torta = df_filtrado_obra.groupby('Entrega').size().reset_index(name='Cantidad')
                        fig_torta = px.pie(
                            df_torta, 
                            values='Cantidad', 
                            names='Entrega',
                            color='Entrega',
                            color_discrete_map={'A Tiempo': '#28a745', 'Atrasado': '#dc3545'},
                            hole=0.4
                        )
                        fig_torta.update_traces(textinfo='percent+label', textfont_size=15)
                        fig_torta.update_layout(showlegend=False, margin=dict(t=20, b=20, l=20, r=20))
                        st.plotly_chart(fig_torta, use_container_width=True)
                    else:
                        st.info("Sin datos de desempeño.")

                # GRÁFICO 2: BARRAS DETALLADAS (Por Pedido y Kilos)
                with col_graf2:
                    st.markdown("##### ⚖️ Detalle de Kilos por Pedido")
                    if not df_final.empty:
                        df_grafico_barras = df_final.groupby(['num_pedido', 'Entrega'])['kg_reales'].sum().reset_index()
                        
                        fig_barras = px.bar(
                            df_grafico_barras, 
                            x='num_pedido', 
                            y='kg_reales', 
                            color='Entrega',
                            labels={'num_pedido': 'Orden de Trabajo (OT)', 'kg_reales': 'Kilos Fabricados'},
                            color_discrete_map={'A Tiempo': '#28a745', 'Atrasado': '#dc3545'},
                            text_auto='.1f'
                        )
                        
                        # Limpieza visual: si hay más de 35 barras, ocultamos los textos superpuestos en el eje X
                        if len(df_grafico_barras) > 35:
                            fig_barras.update_xaxes(showticklabels=False, title_text='Múltiples Pedidos (Usa el Filtro 2 para detallar)')
                        else:
                            fig_barras.update_xaxes(tickangle=-45)
                            
                        fig_barras.update_layout(margin=dict(t=20, b=20, l=20, r=20))
                        st.plotly_chart(fig_barras, use_container_width=True)
                    else:
                        st.info("Sin datos para los filtros seleccionados.")

        else:
            st.info("No hay suficientes pedidos terminados para calcular el desempeño de entregas.")
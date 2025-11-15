import streamlit as st
import requests
import json
from typing import Dict
from openai import OpenAI

# ============================================================
# CONFIG
# ============================================================
WHAPI_TOKEN = "Tu_Api_Aki"
OPENAI_API_KEY = "Tu_Api_2_Aki"

client = OpenAI(api_key=OPENAI_API_KEY)

STUDENTS = {
    "+51947965332": "Diego Quispe",
    "+51972355676": "Marcelino Maita",
}

# feedback_local[curso][tarea][telefono] = {feedback, nota}
if "feedback_local" not in st.session_state:
    st.session_state.feedback_local = {}

if "tareas" not in st.session_state:
    st.session_state.tareas = {}   # tareas[curso] = [lista de titulos]

# ============================================================
# WHAPI - subir imagen local
# ============================================================
# ============================================================
# WHAPI - subir imagen local
# ============================================================
def subir_imagen_whapi(file_path: str):
    url = "https://gate.whapi.cloud/media/upload"
    headers = {"Authorization": f"Bearer {WHAPI_TOKEN}"}
    with open(file_path, "rb") as f:
        files = {"file": f}
        response = requests.post(url, headers=headers, files=files)
    try:
        return response.json()
    except:
        return {}

# ============================================================
# WHAPI - enviar mensaje WhatsApp (texto + imagen)
# ============================================================
def enviar_mensaje_whatsapp(telefono: str, texto: str, file_path: str = None):
    # Formatear número al formato que Whapi requiere
    telefono_whatsapp = f"{telefono.replace('+','')}@c.us"

    media_id = None
    if file_path:
        try:
            upload = subir_imagen_whapi(file_path)
            media_id = upload.get("mediaId")
            if not media_id:
                st.warning(f"No se pudo subir la imagen {file_path}, se enviará solo texto.")
        except Exception as e:
            st.warning(f"Error al subir la imagen: {e}. Se enviará solo texto.")
            media_id = None

    # Preparar payload
    if media_id:
        url = "https://gate.whapi.cloud/messages/image"
        payload = {"to": telefono_whatsapp, "media": media_id, "caption": texto}
    else:
        url = "https://gate.whapi.cloud/messages/text"
        payload = {"to": telefono_whatsapp, "body": texto}

    headers = {
        "accept": "application/json",
        "Authorization": f"Bearer {WHAPI_TOKEN}",
        "Content-Type": "application/json",
    }

    r = requests.post(url, headers=headers, json=payload)

    try:
        response_json = r.json()
    except:
        response_json = {"error": "No se pudo decodificar la respuesta de Whapi"}

    if r.status_code != 200 or "error" in response_json:
        st.error(f"Error enviando mensaje a {telefono}: {response_json}")
    else:
        st.success(f"Mensaje enviado a {telefono}")

    return response_json

# ============================================================
# Lógica de crear tarea y enviar
# ============================================================
def crear_tarea_y_evaluar(curso, titulo, instrucciones, file_path, rubrica):
    # Inicializar estructuras
    feedback = st.session_state.feedback_local
    if curso not in feedback:
        feedback[curso] = {}
    if titulo not in feedback[curso]:
        feedback[curso][titulo] = {}

    if curso not in st.session_state.tareas:
        st.session_state.tareas[curso] = []
    st.session_state.tareas[curso].append(titulo)

    # Construir mensaje completo
    texto = (
        f"📌 *Nueva Tarea*\n"
        f"*Curso:* {curso}\n"
        f"*Título:* {titulo}\n"
        f"*Instrucciones:* {instrucciones}\n"
        f"*Rúbrica:* {rubrica}"
    )

    # Enviar mensaje a todos los estudiantes
    for telefono in STUDENTS:
        enviar_mensaje_whatsapp(telefono, texto, file_path)

    # Respuestas simuladas
    respuestas = {
        "+51972355676": "Yo lo resolví así...",
    }

    # Evaluar con GPT
    for telefono, respuesta in respuestas.items():
        evaluacion = evaluar_respuesta_gpt(respuesta, rubrica)
        feedback[curso][titulo][telefono] = evaluacion


# GPT - evaluación de respuesta
# ============================================================
def evaluar_respuesta_gpt(respuesta: str, rubrica: str) -> Dict:
    prompt = f"""
Eres un evaluador de tareas escolares.

RÚBRICA:
{rubrica}

RESPUESTA DEL ESTUDIANTE:
{respuesta}

Devuelve un JSON válido con este formato exacto:
{{
    "feedback": "texto",
    "nota": 0-20
}}
"""
    completion = client.responses.create(
        model="gpt-4.1-mini",
        input=prompt,
        max_output_tokens=300,
        temperature=0.2,
    )

    text = completion.output_text
    try:
        return json.loads(text)
    except:
        return {"feedback": text, "nota": 0}

# ============================================================
# LÓGICA - crear tarea y evaluar


def crear_tarea_y_evaluar(curso, titulo, instrucciones, file_path, rubrica):
    # Inicializar estructuras
    feedback = st.session_state.feedback_local
    if curso not in feedback:
        feedback[curso] = {}
    if titulo not in feedback[curso]:
        feedback[curso][titulo] = {}

    if curso not in st.session_state.tareas:
        st.session_state.tareas[curso] = []
    st.session_state.tareas[curso].append(titulo)

    # Construir mensaje completo
    texto = (
        f"📌 *Nueva Tarea*\n"
        f"*Curso:* {curso}\n"
        f"*Título:* {titulo}\n"
        f"*Instrucciones:* {instrucciones}\n"
        f"*Rúbrica:* {rubrica}"
    )

    # Subir imagen si existe
    media_id = None
    if file_path:
        try:
            upload = subir_imagen_whapi(file_path)
            media_id = upload.get("mediaId")
            if not media_id:
                st.warning("No se pudo subir la imagen a Whapi. Se enviará solo el texto.")
        except Exception as e:
            st.warning(f"Error al subir la imagen: {e}. Se enviará solo el texto.")
            media_id = None

    # Enviar mensaje a todos los estudiantes
    for telefono in STUDENTS:
        enviar_mensaje_whatsapp(telefono, texto, file_path)

    # Respuestas simuladas (en producción vendrán del webhook de Whapi)
    respuestas = {
        "+51947965332": "Yo creo que es 8",
        # "+51972355676": "Yo lo resolví así...",
    }

    # Evaluar con GPT
    for telefono, respuesta in respuestas.items():
        evaluacion = evaluar_respuesta_gpt(respuesta, rubrica)
        feedback[curso][titulo][telefono] = evaluacion

# ==========================================================
# STREAMLIT UI
# ============================================================
st.title("📚 Plataforma de Tareas por WhatsApp - MVP")

menu = st.sidebar.selectbox(
    "Navegación",
    ["Crear Tarea", "Ver Tareas", "Reporte"],
)

# ------------------------------------------------------------
# CREAR TAREA
# ------------------------------------------------------------
if menu == "Crear Tarea":
    st.header("Crear nueva tarea")

    curso = st.text_input("Curso", "Matemática")
    titulo = st.text_input("Título de la tarea")
    instrucciones = st.text_area("Instrucciones")
    rubrica = st.text_area("Rúbrica de evaluación")

    image_file = st.file_uploader("Subir imagen de la tarea", type=["jpg","png","jpeg"])

    file_path = None
    if image_file is not None:
        file_path = f"temp_{image_file.name}"
        with open(file_path, "wb") as f:
            f.write(image_file.read())

    if st.button("Enviar tarea"):
        if not all([curso, titulo, instrucciones, rubrica]):
            st.error("Complete todos los campos")
        else:
            crear_tarea_y_evaluar(curso, titulo, instrucciones, file_path, rubrica)
            st.success("Tarea enviada y evaluada automáticamente")

# ------------------------------------------------------------
# VER TAREAS
# ------------------------------------------------------------
elif menu == "Ver Tareas":
    st.header("Tareas creadas")

    curso = st.text_input("Curso a mostrar", "Matemática")

    if curso in st.session_state.tareas:
        st.write("### Lista de tareas")
        for t in st.session_state.tareas[curso]:
            st.write(f"- {t}")
    else:
        st.info("No hay tareas registradas para este curso.")

# ------------------------------------------------------------
# REPORTE
# ------------------------------------------------------------
elif menu == "Reporte":
    st.header("Reporte de Evaluaciones")

    curso = st.text_input("Curso", "Matemática")

    data = st.session_state.feedback_local.get(curso, {})

    if not data:
        st.info("No hay evaluaciones para este curso.")
    else:
        for titulo, resultados in data.items():
            st.subheader(f"Tarea: {titulo}")
            for telefono, ev in resultados.items():
                nombre = STUDENTS.get(telefono, telefono)
                st.write(f"**{nombre} ({telefono})**")
                st.write(f"Nota: {ev['nota']}")
                st.write(f"Feedback: {ev['feedback']}")
                st.markdown("---")

import os
import json
import uvicorn
import httpx
import google.generativeai as genai
from fastapi import FastAPI, Request, Form, UploadFile, File, HTTPException, Depends
from fastapi.responses import HTMLResponse, RedirectResponse
from fastapi.templating import Jinja2Templates
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field
from typing import Optional, List, Dict
from datetime import datetime
import mimetypes
import logging
from contextlib import asynccontextmanager

# --- Configuración y Constantes ---

# Carga variables de entorno
from dotenv import load_dotenv
load_dotenv()

GEMINI_API_KEY = os.getenv("GEMINI_API_KEY")
WHAPI_TOKEN = os.getenv("WHAPI_TOKEN")
WHAPI_BASE_URL = "https://gate.whapi.cloud/messages"

# Configura el logging
logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)

# Configura Gemini
if not GEMINI_API_KEY:
    logger.warning("GEMINI_API_KEY no encontrada. La evaluación de IA fallará.")
else:
    genai.configure(api_key=GEMINI_API_KEY)

# Estudiantes hardcodeados (Corregido sin el '+')
ESTUDIANTES = {
    "51947965332": "Diego Quispe",
    "51972355676": "Marcelino Maita" # Asegúrate que este número sea correcto
}
NUMEROS_ESTUDIANTES = list(ESTUDIANTES.keys())

# Archivo de datos
DATA_FILE = "data.json"

# Plantillas y archivos estáticos
templates = Jinja2Templates(directory="templates")
STATIC_DIR = "static"
os.makedirs(os.path.join(STATIC_DIR, "uploads"), exist_ok=True)

# --- Estructura de Datos (Estado Global) ---

data_store = {}

def load_data():
    global data_store
    try:
        if os.path.exists(DATA_FILE):
            with open(DATA_FILE, "r", encoding="utf-8") as f:
                data_store = json.load(f)
                logger.info("Datos cargados desde %s", DATA_FILE)
        else:
            data_store = { "Matemática": { "tareas": {}, "tarea_activa": None } }
            save_data()
            logger.info("Creando %s inicial.", DATA_FILE)
    except Exception as e:
        logger.error("Error al cargar datos: %s. Iniciando con datos vacíos.", e)
        data_store = { "Matemática": { "tareas": {}, "tarea_activa": None } }

def save_data():
    global data_store
    try:
        with open(DATA_FILE, "w", encoding="utf-8") as f:
            json.dump(data_store, f, indent=4, ensure_ascii=False)
        logger.info("Datos guardados en %s", DATA_FILE)
    except Exception as e:
        logger.error("Error al guardar datos: %s", e)

# --- Eventos de Ciclo de Vida de FastAPI ---

@asynccontextmanager
async def lifespan(app: FastAPI):
    load_data()
    yield
    save_data()

app = FastAPI(lifespan=lifespan)
app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")

# --- Funciones Auxiliares (WhatsApp y Gemini) ---

async def send_whatsapp_message(phone: str, text: str, image_url: Optional[str] = None):
    if not WHAPI_TOKEN:
        logger.error("WHAPI_TOKEN no está configurado. No se puede enviar mensaje.")
        return False

    headers = {
        "Authorization": f"Bearer {WHAPI_TOKEN}",
        "Content-Type": "application/json"
    }

    async with httpx.AsyncClient() as client:
        try:
            if image_url:
                payload = { "to": phone, "media": image_url, "caption": text }
                url = f"{WHAPI_BASE_URL}/image"
            else:
                # Para enviar mensajes de solo texto (como el feedback)
                payload = { "to": phone, "body": text }
                url = f"{WHAPI_BASE_URL}/text"

            response = await client.post(url, json=payload, headers=headers, timeout=10)

            if response.status_code == 200:
                logger.info("Mensaje de WhatsApp enviado a %s", phone)
                return True
            else:
                logger.error("Error al enviar WhatsApp a %s (Status: %d): %s", phone, response.status_code, response.text)
                return False
        except Exception as e:
            logger.error("Excepción al enviar WhatsApp: %s", e)
            return False

def parse_gemini_response(response_text: str) -> (Optional[int], str):
    try:
        nota = None
        feedback = "Error al parsear la respuesta de Gemini."

        lines = response_text.strip().splitlines()
        nota_encontrada = False
        feedback_encontrado = False
        parsed_feedback = []

        for line in lines:
            line_lower = line.lower()

            if line_lower.startswith("nota:") and not nota_encontrada:
                nota_str = line[5:].strip()
                if nota_str.isdigit():
                    nota = int(nota_str)
                    nota_encontrada = True
            elif line_lower.startswith("feedback:"):
                parsed_feedback.append(line[9:].strip())
                feedback_encontrado = True
            elif feedback_encontrado:
                parsed_feedback.append(line)

        if parsed_feedback:
            feedback = " ".join(parsed_feedback)
        elif not nota_encontrada:
            feedback = response_text.strip()

        return nota, feedback

    except Exception as e:
        logger.error("Error crítico al parsear respuesta de Gemini: %s. Respuesta cruda: %s", e, response_text)
        return None, f"Error de parseo interno. Respuesta IA: {response_text}"

async def call_gemini(task_context: dict, student_answer_text: Optional[str] = None, student_answer_image_url: Optional[str] = None) -> (Optional[int], str):
    if not GEMINI_API_KEY:
        logger.error("Falta GEMINI_API_KEY. Devolviendo evaluación por defecto.")
        return 0, "Evaluación automática no disponible (sin API Key)."

    model = genai.GenerativeModel('gemini-2.5-flash')

    prompt_texto = f"""
Eres un profesor de Matemática de secundaria en Perú.
Evalúa la siguiente respuesta de un estudiante según las instrucciones y la rúbrica proporcionadas.

- Nivel: 1ro a 3ro de secundaria.
- Contexto: evaluación continua por WhatsApp.
- Puntaje: devuelve una nota de 0 a 20 (solo números enteros).
- Feedback: un comentario corto y claro para el estudiante, máximo 3-4 líneas.

IMPORTANTE: Devuelve SIEMPRE tu respuesta en el siguiente formato exacto:

Nota: <número entre 0 y 20>
Feedback: <texto de feedback>

---
Instrucciones del docente:
{task_context.get('instrucciones', 'N/A')}

Rúbrica / criterios:
{task_context.get('rubrica', 'N/A')}

Respuesta del estudiante:
{student_answer_text if student_answer_text else "(El estudiante solo envió la imagen adjunta)"}
"""

    contents = [prompt_texto]

    if student_answer_image_url:
        try:
            async with httpx.AsyncClient() as client:
                response = await client.get(student_answer_image_url, follow_redirects=True, timeout=10)
                response.raise_for_status()

                image_data = response.content
                mime_type = response.headers.get('Content-Type', 'image/jpeg')

                image_part = {"mime_type": mime_type, "data": image_data}
                contents.append(image_part)
                logger.info("Imagen de estudiante adjuntada para Gemini.")

        except Exception as e:
            logger.error("Error al descargar la imagen %s para Gemini: %s", student_answer_image_url, e)
            contents[0] += "\n\n(Hubo un error al procesar la imagen adjunta por el estudiante.)"

    try:
        response = await model.generate_content_async(contents)
        nota, feedback = parse_gemini_response(response.text)
        logger.info("Evaluación de Gemini recibida. Nota: %s", nota)
        return nota, feedback

    except Exception as e:
        logger.error("Error al llamar a Gemini API: %s", e)
        return None, f"Error al contactar al servicio de IA: {e}"

# --- Dependencia para obtener la URL base ---
def get_base_url(request: Request) -> str:
    return str(request.base_url)

# --- Endpoints del Frontend (Docente) ---

@app.get("/", response_class=HTMLResponse)
async def get_index(request: Request):
    return templates.TemplateResponse("index.html", {"request": request})

@app.get("/matematica", response_class=HTMLResponse)
async def get_matematica_dashboard(request: Request):
    tareas_list = []
    if "Matemática" in data_store and "tareas" in data_store["Matemática"]:
        tareas_list = sorted(
            data_store["Matemática"]["tareas"].items(),
            key=lambda item: item[1].get("fecha_creacion", ""),
            reverse=True
        )
    return templates.TemplateResponse("matematica.html", {
        "request": request,
        "tareas": tareas_list,
        "tarea_activa": data_store.get("Matemática", {}).get("tarea_activa")
    })

@app.get("/crear_tarea", response_class=HTMLResponse)
async def get_crear_tarea_form(request: Request):
    return templates.TemplateResponse("crear_tarea.html", {"request": request})

@app.post("/crear_tarea")
async def post_crear_tarea(
    request: Request,
    base_url: str = Depends(get_base_url),
    titulo: str = Form(...),
    instrucciones: str = Form(...),
    rubrica: str = Form(...),
    imagen: Optional[UploadFile] = File(None)
):
    fecha_creacion = datetime.now().isoformat()
    tarea_key = titulo

    if tarea_key in data_store["Matemática"]["tareas"]:
        tarea_key = f"{titulo} ({fecha_creacion.split('T')[0]})"

    image_url_publica = None

    if imagen and imagen.filename:
        try:
            timestamp = datetime.now().strftime("%Y%m%d%H%M%S")
            filename = f"{timestamp}_{imagen.filename}"
            file_path = os.path.join(STATIC_DIR, "uploads", filename)

            with open(file_path, "wb") as buffer:
                buffer.write(await imagen.read())

            image_url_publica = f"{base_url.rstrip('/')}/static/uploads/{filename}"
            logger.info("Imagen de tarea subida y guardada en: %s", image_url_publica)

        except Exception as e:
            logger.error("Error al guardar la imagen de la tarea: %s", e)
            image_url_publica = None

    nueva_tarea = {
        "instrucciones": instrucciones,
        "rubrica": rubrica,
        "fecha_creacion": fecha_creacion,
        "imagen_url": image_url_publica,
        "respuestas": {}
    }

    data_store["Matemática"]["tareas"][tarea_key] = nueva_tarea
    data_store["Matemática"]["tarea_activa"] = tarea_key
    save_data()

    mensaje_whatsapp = f"*Nueva Tarea: {titulo}*\n\n"
    mensaje_whatsapp += f"*Instrucciones:*\n{instrucciones}\n"

    logger.info("Enviando tarea a estudiantes...")
    for phone in NUMEROS_ESTUDIANTES:
        success = await send_whatsapp_message(phone, mensaje_whatsapp, image_url_publica)
        if not success:
            logger.warning("No se pudo enviar la tarea a %s", phone)

    return RedirectResponse(url="/matematica", status_code=303)

@app.get("/reporte", response_class=HTMLResponse)
async def get_reporte(request: Request):
    tareas_data = data_store.get("Matemática", {}).get("tareas", {})
    reporte = []

    tareas_ordenadas = sorted(
        tareas_data.items(),
        key=lambda item: item[1].get("fecha_creacion", ""),
        reverse=True
    )

    for titulo, tarea in tareas_ordenadas:
        respuestas_tarea = []
        for phone, nombre in ESTUDIANTES.items():
            respuesta = tarea.get("respuestas", {}).get(phone)

            if respuesta:
                respuestas_tarea.append({
                    "nombre": nombre, "phone": phone,
                    "nota": respuesta.get("nota", "N/E"),
                    "feedback": respuesta.get("feedback", "-")
                })
            else:
                 respuestas_tarea.append({
                    "nombre": nombre, "phone": phone,
                    "nota": "N/E", "feedback": "Pendiente"
                })

        reporte.append({
            "titulo": titulo,
            "instrucciones": tarea.get("instrucciones"),
            "fecha": tarea.get("fecha_creacion", "").split("T")[0],
            "respuestas": respuestas_tarea
        })

    return templates.TemplateResponse("reporte.html", {"request": request, "reporte": reporte})

# --- Webhook de Whapi (Recepción de Mensajes) ---

class WhapiText(BaseModel):
    body: str

class WhapiImageMedia(BaseModel):
    link: str
    mime_type: Optional[str] = None
    caption: Optional[str] = None

class WhapiMessage(BaseModel):
    from_number: str = Field(..., alias="from")
    type: str
    text: Optional[WhapiText] = None
    image: Optional[WhapiImageMedia] = None
    media: Optional[WhapiImageMedia] = None

class WhapiPayload(BaseModel):
    messages: List[WhapiMessage]


@app.post("/whapi/webhook")
async def whapi_webhook(payload: WhapiPayload):
    """
    Webhook para recibir mensajes de estudiantes desde Whapi.
    (Versión con envío de feedback al estudiante)
    """
    logger.info("Webhook de Whapi recibido y validado.")

    try:
        for message in payload.messages:
            phone = message.from_number

            # 1. Validar remitente
            if phone not in ESTUDIANTES:
                logger.warning("Mensaje recibido de un número no registrado: %s. Ignorando.", phone)
                continue

            nombre_estudiante = ESTUDIANTES[phone]

            # 2. Obtener la tarea activa
            tarea_activa_titulo = data_store["Matemática"].get("tarea_activa")
            if not tarea_activa_titulo:
                logger.warning("Mensaje recibido de %s, pero no hay tarea activa. Ignorando.", phone)
                continue

            if tarea_activa_titulo not in data_store["Matemática"]["tareas"]:
                logger.error("Tarea activa '%s' no encontrada en data_store.", tarea_activa_titulo)
                continue

            tarea_context = data_store["Matemática"]["tareas"][tarea_activa_titulo]

            # 3. Extraer contenido del mensaje
            respuesta_texto = None
            respuesta_imagen_url = None
            respuesta_cruda = ""

            if message.type == "text" and message.text:
                respuesta_texto = message.text.body
                respuesta_cruda = respuesta_texto
                logger.info("Respuesta de texto recibida de %s", nombre_estudiante)

            elif message.type == "image" and (message.image or message.media):
                media_data = message.image or message.media
                respuesta_imagen_url = media_data.link
                respuesta_cruda = respuesta_imagen_url
                if media_data.caption:
                    respuesta_texto = media_data.caption
                    respuesta_cruda += f" (Caption: {media_data.caption})"
                logger.info("Respuesta de imagen recibida de %s (%s)", nombre_estudiante, respuesta_imagen_url)

            else:
                logger.warning("Tipo de mensaje no soportado (%s) de %s. Ignorando.", message.type, nombre_estudiante)
                continue

            # 4. Llamar a Gemini para evaluar (asíncrono)
            logger.info("Enviando respuesta de %s a Gemini para evaluación...", nombre_estudiante)
            nota, feedback = await call_gemini(
                task_context=tarea_context,
                student_answer_text=respuesta_texto,
                student_answer_image_url=respuesta_imagen_url
            )

            # --- INICIO DE LA MODIFICACIÓN (Enviar Feedback) ---

            # 5. Formatear y enviar feedback de vuelta al estudiante
            if nota is not None:
                # Feedback exitoso
                feedback_message = f"¡Hola {nombre_estudiante}! Aquí está la revisión de tu tarea:\n\n"
                feedback_message += f"**Tarea:** {tarea_activa_titulo}\n"
                feedback_message += f"**Nota:** {nota}/20\n"
                feedback_message += f"**Comentario:** {feedback}\n\n"
                feedback_message += "_Esta evaluación fue generada por IA 🤖 y será revisada por tu profesor._"

                logger.info("Enviando feedback de vuelta a %s...", phone)
                await send_whatsapp_message(phone, feedback_message)
            else:
                # Hubo un error en Gemini, notificar al estudiante
                error_message = f"¡Hola {nombre_estudiante}! Recibimos tu tarea '{tarea_activa_titulo}'.\n\nHubo un problema con la evaluación automática. Tu profesor la revisará manualmente."
                logger.warning("Enviando mensaje de error de evaluación a %s", phone)
                await send_whatsapp_message(phone, error_message)

            # --- FIN DE LA MODIFICACIÓN ---

            # 6. Guardar la evaluación en data_store
            if nota is not None:
                logger.info("Evaluación completada para %s. Nota: %s", nombre_estudiante, nota)
            else:
                logger.warning("Evaluación para %s resultó en Nota=None.", nombre_estudiante)

            respuesta_guardada = {
                "nombre": nombre_estudiante,
                "nota": nota,
                "feedback": feedback,
                "respuesta_cruda": respuesta_cruda,
                "timestamp": datetime.now().isoformat()
            }

            if "respuestas" not in data_store["Matemática"]["tareas"][tarea_activa_titulo]:
                data_store["Matemática"]["tareas"][tarea_activa_titulo]["respuestas"] = {}

            data_store["Matemática"]["tareas"][tarea_activa_titulo]["respuestas"][phone] = respuesta_guardada
            save_data() # Guardamos en JSON después de cada evaluación

    except Exception as e:
        logger.error("Error procesando el webhook de Whapi: %s", e)
        raise HTTPException(status_code=500, detail=f"Error interno procesando el webhook: {e}")

    # 7. Responder a Whapi
    return {"status": "ok", "message": "Webhook procesado"}


# --- Ejecución del Servidor ---
if __name__ == "__main__":
    if not GEMINI_API_KEY:
        print("ADVERTENCIA: GEMINI_API_KEY no está configurada.")
    if not WHAPI_TOKEN:
        print("ADVERTENCIA: WHAPI_TOKEN no está configurada.")

    print("Iniciando servidor MVP en http://127.0.0.1:8000")
    uvicorn.run("main:app", host="127.0.0.1", port=8000, reload=True)
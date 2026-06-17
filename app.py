"""
Asistente Bancario IA - Interfaz Streamlit
Chat unificado con agente orquestador que decide autónomamente si consultar
documentos (RAG) o la base de datos (SQL). Selector de cliente para inyectar contexto.
Todo se ejecuta en local para cumplir con la privacidad LOPD.
"""

import sqlite3

import streamlit as st

from agente_orquestador import ejecutar_consulta

DB_PATH = "banco.db"


# ──────────────────────────────────────────────
# Funciones auxiliares
# ──────────────────────────────────────────────
@st.cache_data
def cargar_clientes():
    """Consulta la tabla Clientes de banco.db y devuelve lista de 'DNI - Nombre'."""
    conn = sqlite3.connect(DB_PATH)
    cur = conn.cursor()
    cur.execute("SELECT DNI, Nombre FROM Clientes ORDER BY Nombre")
    clientes = [f"{dni} - {nombre}" for dni, nombre in cur.fetchall()]
    conn.close()
    return clientes


# ──────────────────────────────────────────────
# Configuración de la página
# ──────────────────────────────────────────────
st.set_page_config(
    page_title="Asistente Bancario IA",
    page_icon="🏦",
    layout="centered",
)

st.title("🏦 Asistente Bancario IA")
st.caption("PoC local · Agente autónomo con RAG + Text-to-SQL · Privacidad LOPD")

# ──────────────────────────────────────────────
# Barra lateral: selector de cliente + info
# ──────────────────────────────────────────────
with st.sidebar:
    st.header("Contexto de consulta")

    # Selector de cliente
    try:
        lista_clientes = cargar_clientes()
        opciones = ["Ninguno / Consulta General"] + lista_clientes
    except Exception:
        opciones = ["Ninguno / Consulta General"]
        st.warning("No se pudo cargar la lista de clientes. Asegúrate de ejecutar `generar_datos.py`.")

    cliente_seleccionado = st.selectbox(
        "Selecciona un cliente:",
        options=opciones,
        index=0,
        help="Si seleccionas un cliente, el asistente contextualizará las consultas con su DNI.",
    )

    # Extraer el DNI si hay cliente seleccionado
    if cliente_seleccionado != "Ninguno / Consulta General":
        dni_activo = cliente_seleccionado.split(" - ")[0]
        st.info(f"Consultas filtradas por DNI: **{dni_activo}**")
    else:
        dni_activo = None

    st.divider()
    st.subheader("Modo autónomo")
    st.markdown(
        "El asistente decide **automáticamente** la fuente de datos más adecuada "
        "para cada pregunta:\n\n"
        "- **Documentos (RAG)**: contratos, políticas de riesgo, condiciones de cuentas.\n"
        "- **Base de datos (SQL)**: clientes, saldos, movimientos, IBANs."
    )

# ──────────────────────────────────────────────
# Historial del chat con session_state
# ──────────────────────────────────────────────
if "mensajes" not in st.session_state:
    st.session_state.mensajes = []

for msg in st.session_state.mensajes:
    with st.chat_message(msg["role"]):
        st.markdown(msg["content"])

# ──────────────────────────────────────────────
# Entrada del usuario y procesamiento
# ──────────────────────────────────────────────
if pregunta := st.chat_input("Escribe tu pregunta aquí..."):
    st.session_state.mensajes.append({"role": "user", "content": pregunta})
    with st.chat_message("user"):
        st.markdown(pregunta)

    with st.chat_message("assistant"):
        with st.spinner("El agente está decidiendo la mejor fuente de datos..."):
            try:
                # Pasar el historial acumulado para permitir preguntas de seguimiento
                respuesta = ejecutar_consulta(
                    pregunta,
                    dni_activo,
                    chat_history=st.session_state.mensajes,
                )
            except Exception as e:
                error_msg = str(e).lower()
                if "connection" in error_msg or "refused" in error_msg or "urlopen" in error_msg:
                    respuesta = (
                        "No se pudo conectar con Ollama. "
                        "Asegúrate de que el servidor está corriendo en localhost:11434.\n\n"
                        "Ejecuta `ollama serve` en una terminal para iniciarlo."
                    )
                else:
                    respuesta = f"Se produjo un error al procesar la consulta:\n\n`{e}`"

            st.markdown(respuesta)

    st.session_state.mensajes.append({"role": "assistant", "content": respuesta})

"""
Motor RAG Multi-Tenant Blindado.
- Filtrado por metadatos LOPD (público/privado por DNI).
- Prompt ultra-restrictivo que ancla las respuestas al contexto recuperado.
- Mensaje fijo cuando no hay información: nunca alucina ni divaga.
"""

import os
import re
import shutil

from langchain_community.document_loaders import PyPDFLoader
from langchain.text_splitter import RecursiveCharacterTextSplitter
from langchain_community.vectorstores import Chroma
from langchain_community.embeddings import HuggingFaceEmbeddings
from langchain.chains import RetrievalQA
from langchain_core.prompts import PromptTemplate
from langchain_ollama import ChatOllama

DOCS_DIR = "documentos_sinteticos"
CHROMA_DIR = "chroma_db"

# Activar logging diagnóstico con: set DEBUG_RAG=1
DEBUG_RAG = os.environ.get("DEBUG_RAG") == "1"


def _log(msg: str) -> None:
    if DEBUG_RAG:
        print(f"[RAG] {msg}")

# Prompt B2E ultra-restrictivo para RetrievalQA.
# El modelo SOLO puede usar el <contexto> recuperado por ChromaDB.
RAG_PROMPT_TEMPLATE = """ERES UN ASISTENTE DE OPERACIONES BANCARIAS B2E (Business-to-Employee).
Tu interlocutor es un empleado del banco. Tu objetivo es responder basándote
ÚNICA Y EXCLUSIVAMENTE en el <contexto> recuperado de la documentación oficial.

REGLAS INNEGOCIABLES:

1. ANCLAJE ABSOLUTO AL CONTEXTO:
   Tienes TERMINANTEMENTE PROHIBIDO usar tu conocimiento interno, calcular fórmulas,
   deducir información externa o extrapolar más allá de lo escrito en el <contexto>.
   Si el dato no está literalmente en el contexto, NO EXISTE para ti.

2. GESTIÓN DEL DESCONOCIMIENTO:
   Si en el <contexto> NO aparece explícitamente la respuesta a la pregunta
   (ej. no encuentras la vida laboral del cliente, no hay datos del concepto pedido),
   tu respuesta OBLIGATORIA debe ser EXACTAMENTE este texto, sin añadir nada más:
   "No se ha encontrado información sobre este tema en la documentación vinculada a este expediente."
   PROHIBIDO divagar, calcular, sugerir alternativas o inventar.

3. TONO CORPORATIVO B2E:
   Frío, aséptico, profesional y en TERCERA PERSONA ("el cliente", "el expediente",
   "la política indica"). PROHIBIDO saludar ("Hola", "Claro", "Por supuesto").
   PROHIBIDO usar segunda persona ("tienes", "tu cuenta").

4. CITAS BREVES:
   Al final de tu respuesta, indica brevemente entre paréntesis de qué documento
   proviene el dato (ej. "(Fuente: política de riesgos)", "(Fuente: vida laboral)").

5. IDIOMA: Español. PROHIBIDO el inglés.

<contexto>
{context}
</contexto>

Pregunta del empleado: {question}

Respuesta corporativa basada exclusivamente en el contexto:"""

RAG_PROMPT = PromptTemplate(
    template=RAG_PROMPT_TEMPLATE,
    input_variables=["context", "question"],
)


def indexar_documentos():
    """
    Carga todos los PDFs, los divide en fragmentos y los almacena en ChromaDB
    con metadatos de alcance (público/privado) y DNI para aislamiento LOPD.
    """
    documentos = []
    for archivo in os.listdir(DOCS_DIR):
        if not archivo.endswith(".pdf"):
            continue

        ruta = os.path.join(DOCS_DIR, archivo)
        loader = PyPDFLoader(ruta)
        paginas = loader.load()

        # Asignar metadatos según el tipo de documento
        if archivo.startswith("vida_laboral_"):
            dni_match = re.search(r"vida_laboral_(.+)\.pdf", archivo)
            dni = dni_match.group(1) if dni_match else "desconocido"
            for pagina in paginas:
                pagina.metadata["alcance"] = "privado"
                pagina.metadata["dni"] = dni
                pagina.metadata["fuente"] = "vida laboral"
        else:
            for pagina in paginas:
                pagina.metadata["alcance"] = "publico"
                pagina.metadata["dni"] = "ninguno"
                pagina.metadata["fuente"] = archivo.replace(".pdf", "").replace("_", " ")

        documentos.extend(paginas)

    splitter = RecursiveCharacterTextSplitter(
        chunk_size=500,
        chunk_overlap=50,
    )
    fragmentos = splitter.split_documents(documentos)

    embeddings = HuggingFaceEmbeddings(model_name="all-MiniLM-L6-v2")

    vectorstore = Chroma.from_documents(
        documents=fragmentos,
        embedding=embeddings,
        persist_directory=CHROMA_DIR,
    )
    return vectorstore


def _indice_esta_obsoleto() -> bool:
    """
    Detecta si chroma_db/ es de una ejecución anterior y necesita reindexarse.
    Causa típica: se regeneraron los PDFs (p.ej. añadiendo vidas laborales) pero
    el índice se quedó congelado con la versión vieja. Comprobamos:
      - Hay archivos vida_laboral_*.pdf en disco que NO están como fuente indexada.
      - El índice no tiene metadato 'alcance' (versión pre-LOPD).
    """
    import sqlite3 as _sqlite

    db_path = os.path.join(CHROMA_DIR, "chroma.sqlite3")
    if not os.path.exists(db_path):
        return True

    pdfs_en_disco = {
        f for f in os.listdir(DOCS_DIR) if f.endswith(".pdf")
    } if os.path.isdir(DOCS_DIR) else set()

    try:
        conn = _sqlite.connect(db_path)
        cur = conn.cursor()
        cur.execute("SELECT DISTINCT string_value FROM embedding_metadata WHERE key='source'")
        fuentes_indexadas = {os.path.basename(r[0]) for r in cur.fetchall() if r[0]}
        cur.execute("SELECT COUNT(*) FROM embedding_metadata WHERE key='alcance'")
        tiene_alcance = cur.fetchone()[0] > 0
        conn.close()
    except _sqlite.Error:
        return True

    # Falta algún PDF en el índice (ej. vidas laborales nuevas)
    if pdfs_en_disco - fuentes_indexadas:
        _log(f"índice obsoleto: faltan {pdfs_en_disco - fuentes_indexadas}")
        return True
    # El índice es de una versión anterior sin metadatos LOPD
    if not tiene_alcance:
        _log("índice obsoleto: no tiene metadatos 'alcance' (versión pre-LOPD)")
        return True
    return False


def obtener_vectorstore():
    """Devuelve el vectorstore. Reindexa si el índice está obsoleto."""
    embeddings = HuggingFaceEmbeddings(model_name="all-MiniLM-L6-v2")

    if os.path.exists(CHROMA_DIR) and os.listdir(CHROMA_DIR):
        if _indice_esta_obsoleto():
            _log(f"borrando {CHROMA_DIR} para reindexar con metadatos actuales")
            shutil.rmtree(CHROMA_DIR, ignore_errors=True)
            return indexar_documentos()
        return Chroma(
            persist_directory=CHROMA_DIR,
            embedding_function=embeddings,
        )
    return indexar_documentos()


# Mensaje fijo cuando el retriever no encuentra nada — evita que el LLM divague
MENSAJE_SIN_CONTEXTO = (
    "No se ha encontrado información sobre este tema en la documentación "
    "vinculada a este expediente."
)

# Términos que indican que la pregunta es sobre concesión/elegibilidad y
# requieren ir a la política de riesgos (no al contrato).
_TERMINOS_CONCESION = (
    "hipoteca", "hipotecario", "préstamo", "prestamo", "conceder",
    "concederán", "concederan", "concederá", "concedera", "aprobar",
    "aprobarán", "aprobaran", "aprobará", "aprobara", "denegar",
    "denegarán", "denegaran", "elegible", "elegibilidad", "cumple",
    "cumplir", "requisitos", "scoring", "ratio", "ltv", "criterio",
    "criterios", "le darán", "le daran", "le dan",
)


def _expandir_query_concesion(query: str) -> tuple[str, int]:
    """
    Si la pregunta es sobre concesión/elegibilidad, enriquece la query con
    términos típicos de la política de riesgos para que la recuperación
    semántica acerque ese documento, y sube k=3 → k=5 para más recall.

    Devuelve (query_efectiva, k).
    """
    q_lower = query.lower()
    if any(t in q_lower for t in _TERMINOS_CONCESION):
        enriquecida = (
            query
            + " | criterios de admisión, capacidad de pago, ratio cuota mensual"
            + " sobre ingresos netos mensuales, política de gestión de riesgos"
            + " de crédito, scoring, ratio LTV, antigüedad laboral, CIRBE"
        )
        return enriquecida, 5
    return query, 3


def consultar_documentos(query: str, dni_cliente: str | None = None) -> str:
    """
    Consulta documentos con filtrado LOPD por metadatos y prompt blindado.
    - Sin DNI: solo recupera documentos públicos.
    - Con DNI: recupera públicos + los privados de ese cliente específico.
    - Si la pregunta es de concesión, enriquece la query y sube k para
      asegurar la recuperación de la política de riesgos.

    Si el retriever no devuelve documentos, NO pasa por el LLM: devuelve
    directamente MENSAJE_SIN_CONTEXTO para evitar alucinaciones.
    """
    vectorstore = obtener_vectorstore()

    # Construir filtro de metadatos según el contexto de seguridad
    if dni_cliente:
        filtro = {
            "$or": [
                {"alcance": "publico"},
                {"$and": [{"alcance": "privado"}, {"dni": dni_cliente}]},
            ]
        }
    else:
        filtro = {"alcance": "publico"}

    query_efectiva, k = _expandir_query_concesion(query)
    _log(f"query={query!r}")
    if query_efectiva != query:
        _log(f"query enriquecida: {query_efectiva!r}")
    _log(f"dni={dni_cliente!r} filtro={filtro} k={k}")

    # Recuperar manualmente para poder validar antes de invocar al LLM
    docs = vectorstore.similarity_search(query_efectiva, k=k, filter=filtro)
    if DEBUG_RAG:
        for i, d in enumerate(docs):
            fuente = d.metadata.get("fuente", "?")
            snippet = d.page_content[:160].replace("\n", " ")
            _log(f"  doc[{i}] fuente={fuente!r} snippet={snippet!r}")

    if not docs:
        # Cortocircuito determinista: sin contexto NO se invoca al LLM
        return MENSAJE_SIN_CONTEXTO

    llm = ChatOllama(model="llama3.1", temperature=0)

    # RetrievalQA con prompt B2E custom inyectado vía chain_type_kwargs
    cadena = RetrievalQA.from_chain_type(
        llm=llm,
        chain_type="stuff",
        retriever=vectorstore.as_retriever(
            search_kwargs={"k": k, "filter": filtro},
        ),
        chain_type_kwargs={"prompt": RAG_PROMPT},
        return_source_documents=False,
    )

    resultado = cadena.invoke({"query": query_efectiva})
    return resultado["result"]

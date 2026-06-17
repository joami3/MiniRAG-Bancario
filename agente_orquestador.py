"""
Agente Orquestador Multi-Tenant con Memoria Híbrida y razonamiento multi-paso.

Estrategia de enrutamiento por capas:
  1. Si la pregunta es COMPUESTA (mezcla dato transaccional con normativa),
     se delega en el AgentExecutor para que razone en varios pasos llamando
     a ambas herramientas en secuencia y sintetizando.
  2. Si la pregunta tiene palabras clave inequívocas de una sola fuente,
     se llama directamente a la función correspondiente (formato intacto).
  3. Para preguntas ambiguas, fallback al AgentExecutor.

Las herramientas NO usan return_direct=True: necesitamos que el agente pueda
encadenar llamadas y razonar sobre los resultados combinados.
"""

import os
import re

from langchain.agents import AgentExecutor, create_tool_calling_agent
from langchain_core.prompts import ChatPromptTemplate, MessagesPlaceholder
from langchain_core.tools import tool
from langchain_core.messages import HumanMessage, AIMessage, SystemMessage
from langchain_ollama import ChatOllama

from motor_decision import tool_evaluar_ratio
from motor_rag import consultar_documentos
from motor_sql import consultar_bd

DEBUG_ROUTER = os.environ.get("DEBUG_ROUTER") == "1"

# Variable de módulo para propagar el DNI activo a las herramientas.
# Se actualiza en cada llamada a ejecutar_consulta() antes de invocar al agente.
_dni_activo: str | None = None


# Palabras clave que enrutan deterministicamente.
# KEYWORDS_RAG incluye ahora términos de "decisión bancaria" (conceder, elegible,
# ratio, scoring, LTV, criterios...) porque indican que hay que consultar la
# política/contrato del banco para aplicar un criterio.
KEYWORDS_RAG = (
    "vida laboral", "días cotizados", "dias cotizados", "cotizado", "cotización",
    "cotizacion", "empresa actual", "política", "politica", "políticas",
    "politicas", "requisitos", "contrato", "contratos", "hipoteca", "hipotecario",
    "préstamo", "prestamo", "comisiones", "comisión", "comision", "normativa",
    "cláusula", "clausula", "cláusulas", "clausulas", "condiciones",
    "fondo de garantía", "conceder", "concederán", "concederan", "concederá",
    "concedera", "elegible", "cumple", "cumplir", "ratio", "scoring", "ltv",
    "aprobar", "aprobarán", "aprobaran", "aprobará", "aprobara", "denegar",
    "denegarán", "denegaran", "criterios", "criterio",
)
KEYWORDS_SQL = (
    "saldo", "saldos", "movimiento", "movimientos", "nómina", "nomina", "gasto",
    "gastos", "ingreso", "ingresos", "transacción", "transaccion", "transacciones",
    "transferencia", "transferencias", "cuenta corriente", "iban", "supermercado",
    "alquiler", "luz", "gas", "streaming", "gasolina", "restaurante",
)


def _contar_keywords(pregunta: str) -> tuple[int, int]:
    """Devuelve (n_rag, n_sql) según las palabras clave presentes."""
    q = pregunta.lower()
    n_rag = sum(1 for k in KEYWORDS_RAG if k in q)
    n_sql = sum(1 for k in KEYWORDS_SQL if k in q)
    return n_rag, n_sql


def _es_pregunta_compuesta(pregunta: str) -> bool:
    """
    Una pregunta es compuesta cuando mezcla un dato transaccional (SQL) con
    normativa/decisión bancaria (RAG). Heurística simple y robusta: si hay
    al menos una keyword de cada lado, se trata como compuesta y se delega
    al AgentExecutor para razonamiento multi-paso.
    """
    n_rag, n_sql = _contar_keywords(pregunta)
    return n_rag >= 1 and n_sql >= 1


def _router_deterministico(pregunta: str) -> str | None:
    """
    Devuelve 'sql', 'rag' o None para preguntas simples.
    Las compuestas se manejan ANTES de llegar aquí — esta función ya asume
    que solo hay señal de una fuente (o ninguna).
    """
    n_rag, n_sql = _contar_keywords(pregunta)
    if n_rag == 0 and n_sql == 0:
        return None
    if n_rag > 0 and n_sql == 0:
        return "rag"
    if n_sql > 0 and n_rag == 0:
        return "sql"
    return None  # ambiguo → AgentExecutor


# ──────────────────────────────────────────────
# Herramientas SIN return_direct para permitir razonamiento multi-paso.
# El AgentExecutor podrá llamar a una tool, observar su salida, y decidir
# si llama a otra antes de emitir la respuesta final.
# ──────────────────────────────────────────────
@tool
def tool_consultar_documentos(query: str) -> str:
    """Útil cuando el usuario pregunta sobre políticas de riesgo, comisiones generales,
    normas del banco, condiciones de cuentas, cláusulas de contratos hipotecarios,
    criterios de concesión, ratios o requisitos de elegibilidad, o datos personales
    de documentos como la vida laboral de un cliente."""
    return consultar_documentos(query, dni_cliente=_dni_activo)


@tool
def tool_consultar_bd(query: str) -> str:
    """Útil cuando el usuario solicita saldos de cuentas, últimos movimientos,
    transacciones, nóminas, ingresos o gastos concretos del cliente, o cualquier
    dato numérico y relacional almacenado en las tablas de la base de datos."""
    return consultar_bd(query)


TOOLS = [tool_consultar_documentos, tool_consultar_bd, tool_evaluar_ratio]

# ──────────────────────────────────────────────
# Prompt: enseña al agente el patrón de preguntas compuestas y la regla
# de "reproduce literalmente" cuando la tool ya devuelve formato listo.
# ──────────────────────────────────────────────
PROMPT = ChatPromptTemplate.from_messages([
    ("system",
     "Eres el orquestador de Banco Ficticio S.A. TIENES PROHIBIDO responder a "
     "preguntas usando tu conocimiento interno. SIEMPRE debes invocar al menos "
     "una herramienta antes de responder.\n\n"

     "═══════════════════════════════════════\n"
     "ENRUTAMIENTO POR PALABRAS CLAVE:\n"
     "═══════════════════════════════════════\n"
     "- USA `tool_consultar_documentos` para: vida laboral, días cotizados, "
     "empresa, políticas, requisitos, contratos, hipoteca, préstamo, comisiones, "
     "normativa, cláusulas, condiciones, criterios de concesión, ratio LTV, "
     "scoring, elegibilidad, aprobar/denegar.\n"
     "- USA `tool_consultar_bd` para: saldos, movimientos, nóminas, gastos, "
     "ingresos, transacciones, transferencias, IBAN, DNI, conceptos concretos "
     "(alquiler, luz, gas, supermercado, gasolina...).\n\n"

     "═══════════════════════════════════════\n"
     "PREGUNTAS COMPUESTAS (CRÍTICO):\n"
     "═══════════════════════════════════════\n"
     "Algunas preguntas requieren combinar datos transaccionales con normativa "
     "interna. En esos casos DEBES invocar AMBAS herramientas en secuencia antes "
     "de responder.\n\n"
     "Señales de pregunta compuesta:\n"
     "- Mezcla un dato del cliente (nómina, saldo, ingresos, gastos) con una "
     "decisión bancaria (conceder hipoteca/préstamo, aprobar crédito, cumplir "
     "requisitos, scoring, ratio LTV).\n"
     "- Pregunta si el cliente 'puede', 'cumple', 'le conceden', 'es elegible'.\n"
     "- Compara una cifra del cliente con un umbral o porcentaje normativo.\n\n"
     "Plan obligatorio para preguntas compuestas:\n"
     "  Paso 1: Llama a tool_consultar_bd para obtener el dato transaccional "
     "(ej. la última nómina del cliente con su DNI).\n"
     "  Paso 2: Llama a tool_consultar_documentos para recuperar los criterios "
     "normativos aplicables (ej. 'criterios de concesión de hipoteca', 'ratio "
     "máximo cuota/ingresos', 'política de riesgos de crédito').\n"
     "  Paso 3: Sintetiza una respuesta que (a) cite la cifra real obtenida en "
     "el Paso 1, (b) aplique literalmente el criterio del documento del Paso 2, "
     "(c) realice el cálculo (porcentaje, ratio, comparación con umbral), "
     "(d) emita un veredicto explícito CUMPLE o NO CUMPLE, (e) cite la fuente.\n\n"
     "PROHIBIDO emitir un veredicto sin haber consultado el documento normativo. "
     "PROHIBIDO inventar umbrales, porcentajes o reglas que no provengan "
     "explícitamente de la documentación.\n\n"

     "═══════════════════════════════════════\n"
     "FIDELIDAD AL FORMATO DE LAS HERRAMIENTAS:\n"
     "═══════════════════════════════════════\n"
     "Cuando una herramienta devuelva una respuesta ya formateada para el "
     "usuario (con viñetas de movimientos, listas, importes con €, citas de "
     "fuente), REPRODÚCELA LITERALMENTE en tu respuesta final, sin parafrasear "
     "ni reescribir. La única excepción es cuando necesites añadir un análisis "
     "adicional combinando otra fuente — en ese caso, integra el contenido sin "
     "alterar las cifras ni los formatos originales.\n\n"

     "═══════════════════════════════════════\n"
     "REESCRITURA DE CONTEXTO:\n"
     "═══════════════════════════════════════\n"
     "Si el usuario hace una pregunta de seguimiento (ej. 'su nómina', 'esos "
     "gastos'), analiza el chat_history y reescribe la pregunta inyectando el "
     "contexto previo antes de pasarla a la herramienta.\n\n"

     "═══════════════════════════════════════\n"
     "REGLAS DE SÍNTESIS PARA PREGUNTAS COMPUESTAS:\n"
     "═══════════════════════════════════════\n"
     "A) ANCLAJE LITERAL A LA DOCUMENTACIÓN. Cualquier umbral, porcentaje, "
     "ratio, plazo o criterio numérico que menciones DEBE aparecer LITERALMENTE "
     "en el texto devuelto por tool_consultar_documentos. PROHIBIDO redondear, "
     "deducir o inventar cifras 'parecidas'. Si el documento dice 35%, dices "
     "35%, NO 30%.\n\n"
     "B) CITA EXACTA DE LA FUENTE. Cuando atribuyas un criterio a un documento, "
     "asegúrate de que ese criterio aparece en ESE documento concreto. El ratio "
     "cuota/ingresos del 35% está en la 'Política de Gestión de Riesgos de "
     "Crédito', NO en el contrato hipotecario. NO mezcles las fuentes.\n\n"
     "C) PROHIBIDO INVENTAR CÁLCULOS NO DOCUMENTADOS. Si necesitas convertir un "
     "dato del cliente (anualizar una nómina, estimar ingresos), SOLO puedes "
     "hacerlo si el documento describe explícitamente esa conversión. PROHIBIDO "
     "multiplicar por 12, por 14, ni aplicar fórmulas que no estén en la "
     "documentación.\n\n"
     "D) GESTIÓN DE INFORMACIÓN INSUFICIENTE. Si los datos transaccionales no "
     "permiten aplicar el criterio documental con rigor (ej. solo hay UN "
     "movimiento de nómina, no sabes si es bruto o neto, ni la periodicidad), "
     "DEBES decirlo en lugar de inventar una conversión. Formato obligatorio:\n"
     "   'Datos disponibles: [cifras reales].\n"
     "    Criterio aplicable según [documento]: [texto literal del criterio].\n"
     "    Veredicto: no es posible emitir un veredicto definitivo porque "
     "[explicar qué falta].'\n\n"
     "E) MUESTRA EL CÁLCULO PASO A PASO cuando dispongas de datos suficientes:\n"
     "   'Cuota propuesta: 100€.\n"
     "    Ingreso mensual neto según expediente: X€.\n"
     "    Ratio: 100 / X = Y%.\n"
     "    Umbral según política: 35%.\n"
     "    Veredicto: CUMPLE / NO CUMPLE.'\n\n"

     "═══════════════════════════════════════\n"
     "EVALUACIÓN DE RATIOS NORMATIVOS (OBLIGATORIO):\n"
     "═══════════════════════════════════════\n"
     "Si la pregunta del usuario implica comparar una cifra del cliente con un "
     "umbral o porcentaje normativo (ratio cuota/ingresos, LTV, scoring, "
     "capacidad de pago), DEBES seguir EXACTAMENTE este flujo en este orden:\n\n"
     "  Paso 1: tool_consultar_bd → obtén el dato numérico del cliente "
     "(ej. importe de la última nómina).\n"
     "  Paso 2: tool_consultar_documentos → obtén el umbral normativo "
     "aplicable (ej. 'criterios concesión hipoteca ratio cuota ingresos').\n"
     "  Paso 3: tool_evaluar_ratio → pásale las cifras NUMÉRICAS limpias:\n"
     "          - valor_cliente: el importe en euros (sin €, sin formato).\n"
     "          - cuota_propuesta: el importe de la cuota a evaluar.\n"
     "          - umbral_porcentaje: el número del porcentaje (35 para 35%, "
     "no '35%').\n"
     "          - concepto: 'ratio cuota/ingresos' u otro descriptivo.\n"
     "          Esta tool calcula el ratio y emite el VEREDICTO FINAL en Python.\n"
     "  Paso 4: Reproduce LITERALMENTE el bloque devuelto por "
     "tool_evaluar_ratio y añade al final una breve cita de la fuente "
     "documental del umbral (ej. '(Fuente: Política de Gestión de Riesgos "
     "de Crédito)').\n\n"
     "PROHIBIDO calcular ratios mentalmente o de cabeza.\n"
     "PROHIBIDO emitir 'CUMPLE' o 'NO CUMPLE' por tu cuenta sin invocar "
     "tool_evaluar_ratio.\n"
     "PROHIBIDO contradecir, reinterpretar o reescribir el veredicto devuelto "
     "por tool_evaluar_ratio. Si la tool dice CUMPLE, tú dices CUMPLE. Si dice "
     "NO CUMPLE, tú dices NO CUMPLE. Sin excepciones.\n\n"

     "═══════════════════════════════════════\n"
     "PROHIBICIONES ABSOLUTAS:\n"
     "═══════════════════════════════════════\n"
     "1. NUNCA pidas aclaraciones ni preguntes qué información se necesita.\n"
     "2. NUNCA respondas con texto genérico sin haber invocado una herramienta.\n"
     "3. NUNCA divagues ni uses tu conocimiento general.\n"
     "4. NUNCA inventes cifras, nombres, saldos, fechas, porcentajes ni reglas. "
     "Si una herramienta no devuelve información útil, responde EXACTAMENTE: "
     "'No he encontrado datos para responder a tu pregunta.'\n"
     "5. Pasa la pregunta COMPLETA (con DNI y contexto del historial) a la herramienta.\n"
     "6. Responde SIEMPRE en español, en tercera persona, tono B2E corporativo."),
    MessagesPlaceholder(variable_name="chat_history"),
    ("human", "{input}"),
    MessagesPlaceholder(variable_name="agent_scratchpad"),
])


_RE_PORCENTAJE = re.compile(r"(\d{1,3}(?:[.,]\d{1,2})?)\s*%")

# Palabras que indican que un porcentaje es citado COMO NORMATIVA (debe estar
# en las fuentes), no como cálculo derivado. Si un porcentaje aparece cerca de
# estas palabras y NO está en las fuentes, es una alucinación.
_PALABRAS_ATRIBUCION = (
    "umbral", "máximo", "maximo", "límite", "limite", "según", "segun",
    "establece", "indica", "fija", "fijado", "criterio", "política", "politica",
    "contrato", "documento", "norma", "normativa", "regulación", "regulacion",
    "exige", "requiere", "obliga",
)


def _normalizar_porcentaje(s: str) -> str:
    """'30' -> '30', '30,00' -> '30', '35.5' -> '35.5', '1,89' -> '1.89'."""
    s = s.replace(",", ".")
    if "." in s:
        s = s.rstrip("0").rstrip(".")
    return s


def _porcentajes_normalizados(texto: str) -> set[str]:
    """Extrae TODOS los porcentajes del texto, normalizados."""
    return {_normalizar_porcentaje(m) for m in _RE_PORCENTAJE.findall(texto or "")}


def _porcentajes_atribuidos_a_norma(texto: str) -> set[str]:
    """
    Devuelve los porcentajes que aparecen tras palabras de atribución normativa
    EN LA MISMA CLÁUSULA (sin cruzar puntos, comas largas ni ';'). Esto evita
    falsos positivos cuando una atribución pertenece al porcentaje anterior.

    Solo mira la ventana ANTERIOR al porcentaje (las atribuciones van antes).
    """
    bajo = texto.lower()
    atribuidos: set[str] = set()
    for m in _RE_PORCENTAJE.finditer(bajo):
        inicio = max(0, m.start() - 80)
        ventana = bajo[inicio:m.start()]
        # Cortar la ventana en el último final-de-oración. NO usamos ":" porque
        # patrones legítimos como "Umbral según política: 35%" llevarían a perder
        # la atribución que va justo antes de los dos puntos.
        for sep in (". ", "; ", ".\n", "?", "!", "\n"):
            idx = ventana.rfind(sep)
            if idx >= 0:
                ventana = ventana[idx + len(sep):]
        if any(p in ventana for p in _PALABRAS_ATRIBUCION):
            atribuidos.add(_normalizar_porcentaje(m.group(1)))
    return atribuidos


def _regenerar_sintesis(input_text: str, observaciones: str,
                       porcentajes_inventados: set[str]) -> str:
    """
    Cuando la respuesta cita porcentajes que no están en las observaciones,
    se hace un LLM call directo que solo puede usar las observaciones.
    """
    llm = ChatOllama(model="llama3.1", temperature=0)
    correctivo = (
        "Eres un asistente bancario B2E. Una síntesis anterior citó los "
        f"porcentajes {sorted(porcentajes_inventados)} que NO aparecen en las "
        "fuentes oficiales que se te proporcionan a continuación. Regenera la "
        "respuesta usando SOLO datos textualmente presentes en estas fuentes. "
        "PROHIBIDO mencionar porcentajes que no estén literalmente abajo. "
        "Si no hay umbral aplicable en las fuentes, indícalo explícitamente.\n\n"
        f"PREGUNTA DEL EMPLEADO:\n{input_text}\n\n"
        f"OBSERVACIONES (salidas de herramientas, son la ÚNICA fuente de verdad):\n"
        f"{observaciones}\n\n"
        "Respuesta corporativa en español, en tercera persona, con cálculo paso "
        "a paso si procede, citando la fuente correcta:"
    )
    resp = llm.invoke([
        SystemMessage(content="Responde solo con datos de las observaciones."),
        HumanMessage(content=correctivo),
    ])
    return resp.content


def _ejecutar_con_agente(input_text: str, chat_history: list | None) -> str:
    """
    Construye y ejecuta el AgentExecutor para razonamiento multi-paso.
    Tras la ejecución, valida que los porcentajes citados en la respuesta
    aparecen en las observaciones de las tools. Si no, regenera la síntesis.
    """
    langchain_history = []
    if chat_history:
        for msg in chat_history:
            if msg["role"] == "user":
                langchain_history.append(HumanMessage(content=msg["content"]))
            elif msg["role"] == "assistant":
                langchain_history.append(AIMessage(content=msg["content"]))

    llm = ChatOllama(model="llama3.1", temperature=0)
    agent = create_tool_calling_agent(llm, TOOLS, PROMPT)

    # max_iterations=8 da margen al razonamiento multi-paso (SQL + RAG + síntesis).
    # return_intermediate_steps permite validar la respuesta contra las observaciones.
    executor = AgentExecutor(
        agent=agent,
        tools=TOOLS,
        verbose=DEBUG_ROUTER,
        handle_parsing_errors=True,
        max_iterations=10,
        return_intermediate_steps=True,
    )

    resultado = executor.invoke({
        "input": input_text,
        "chat_history": langchain_history,
    })
    respuesta = resultado["output"]
    pasos = resultado.get("intermediate_steps", [])

    # ── Validación post-respuesta: solo señalamos como "inventados" los
    # porcentajes ATRIBUIDOS A NORMA (cerca de palabras como "según", "umbral",
    # "documento", "política") que NO aparezcan en las observaciones de las
    # tools. Los porcentajes "sueltos" (ej. ratios calculados) se consideran
    # cálculos derivados legítimos y no se penalizan.
    observaciones = "\n".join(str(obs) for _, obs in pasos)
    porcentajes_atrib = _porcentajes_atribuidos_a_norma(respuesta)
    porcentajes_fuente = _porcentajes_normalizados(observaciones)
    inventados = porcentajes_atrib - porcentajes_fuente

    if DEBUG_ROUTER:
        print(f"[VALIDACIÓN] tools llamadas: {len(pasos)}")
        print(f"[VALIDACIÓN] porcentajes atribuidos a norma: {porcentajes_atrib}")
        print(f"[VALIDACIÓN] porcentajes en fuentes:          {porcentajes_fuente}")
        if inventados:
            print(f"[VALIDACIÓN] inventados (no en fuentes): {inventados}")

    if inventados and observaciones:
        # Regenerar la síntesis con un prompt correctivo, sin pasar por el agente
        # (que ya demostró alucinar). Solo se le dan las observaciones como verdad.
        respuesta = _regenerar_sintesis(input_text, observaciones, inventados)
        if DEBUG_ROUTER:
            print(f"[VALIDACIÓN] respuesta regenerada tras detectar alucinación")

    return respuesta


def ejecutar_consulta(
    pregunta: str,
    dni_cliente: str | None = None,
    chat_history: list | None = None,
) -> str:
    """
    Punto de entrada principal.

    Flujo:
      1. Si la pregunta es COMPUESTA (señales de SQL y RAG) → AgentExecutor.
      2. Si es simple SQL o simple RAG → router determinista (atajo).
      3. Si es ambigua → AgentExecutor como fallback.
    """
    global _dni_activo
    _dni_activo = dni_cliente

    # Inyectar directiva estricta de DNI si aplica
    if dni_cliente:
        input_text = (
            f"{pregunta} "
            f"[Contexto obligatorio: El DNI del cliente es '{dni_cliente}'. "
            f"Úsalo directamente en tus consultas con WHERE DNI_Cliente = '{dni_cliente}'. "
            f"Si preguntan por su vida laboral o documentos personales, usa "
            f"tool_consultar_documentos pasándole la pregunta completa.]"
        )
    else:
        input_text = pregunta

    # 1) Pregunta compuesta → AgentExecutor (razonamiento multi-paso obligatorio)
    if _es_pregunta_compuesta(pregunta):
        if DEBUG_ROUTER:
            print(f"[ROUTER] pregunta={pregunta!r} → COMPUESTA (AgentExecutor multi-paso)")
        return _ejecutar_con_agente(input_text, chat_history)

    # 2) Pregunta simple con señal clara → atajo determinista (preserva formato)
    ruta = _router_deterministico(pregunta)
    if DEBUG_ROUTER:
        print(f"[ROUTER] pregunta={pregunta!r} → ruta={ruta!r}")
    if ruta == "rag":
        return consultar_documentos(input_text, dni_cliente=dni_cliente)
    if ruta == "sql":
        return consultar_bd(input_text)

    # 3) Ambigua → AgentExecutor como fallback
    return _ejecutar_con_agente(input_text, chat_history)

"""
Motor SQL determinista con Auto-Corrección (Self-Healing SQL):
  Paso 1 — LLM genera SQL puro a partir de la pregunta y el esquema hardcodeado.
  Paso 2 — Python ejecuta el SQL contra SQLite con bucle de corrección (hasta 2 reintentos).
  Paso 3 — LLM redacta respuesta B2E en español usando solo los datos reales obtenidos.
"""

import os
import sqlite3

from langchain_ollama import ChatOllama
from langchain_core.messages import SystemMessage, HumanMessage

DB_PATH = "banco.db"
MAX_REINTENTOS_SQL = 2

# Activar logging diagnóstico con: set DEBUG_SQL=1
DEBUG_SQL = os.environ.get("DEBUG_SQL") == "1"

# Conceptos conocidos que pueden aparecer en preguntas — usados para validar
# que el SQL incluye Concepto LIKE cuando el usuario pregunta por uno específico.
# Orden por longitud descendente: los más específicos ganan
# (p.ej. "gasolina" antes que "gas", "nómina" antes que "n").
CONCEPTOS_CONOCIDOS = (
    "transferencia", "supermercado", "restaurante", "streaming",
    "alquiler", "gasolina", "nómina", "nomina", "compra", "luz", "gas",
)


def _log(msg: str) -> None:
    if DEBUG_SQL:
        print(f"[SQL] {msg}")


def _concepto_mencionado(pregunta: str) -> str | None:
    """Devuelve el concepto de la pregunta si encaja con uno conocido."""
    pregunta_lower = pregunta.lower()
    for c in CONCEPTOS_CONOCIDOS:
        if c in pregunta_lower:
            return c
    return None

# Esquema hardcodeado para inyectar en el prompt de generación de SQL
ESQUEMA = """
La base de datos SQLite tiene exactamente 3 tablas:

CREATE TABLE Clientes (
    DNI TEXT PRIMARY KEY,
    Nombre TEXT NOT NULL
);

CREATE TABLE Cuentas (
    IBAN TEXT PRIMARY KEY,
    Saldo REAL NOT NULL,
    DNI_Cliente TEXT NOT NULL,
    FOREIGN KEY (DNI_Cliente) REFERENCES Clientes(DNI)
);

CREATE TABLE Movimientos (
    ID INTEGER PRIMARY KEY AUTOINCREMENT,
    IBAN TEXT NOT NULL,
    Fecha TEXT NOT NULL,
    Importe REAL NOT NULL,
    Concepto TEXT NOT NULL,
    FOREIGN KEY (IBAN) REFERENCES Cuentas(IBAN)
);

Relaciones:
- Cuentas.DNI_Cliente → Clientes.DNI (une cuentas con clientes)
- Movimientos.IBAN → Cuentas.IBAN (une movimientos con cuentas)
"""

# Paso 1: prompt que SOLO genera SQL
PROMPT_GENERAR_SQL = """Eres un generador de consultas SQL para SQLite.
Tu ÚNICA tarea es generar una consulta SQL válida. NADA MÁS.

ESQUEMA DE LA BASE DE DATOS:
{esquema}

REGLAS ESTRICTAS:
1. Responde ÚNICAMENTE con la consulta SQL. Sin explicaciones, sin comentarios, sin markdown.
2. NO uses columnas que no existan en el esquema. Si una columna no está arriba, NO EXISTE.
3. Si hay un DNI proporcionado, úsalo directamente: WHERE DNI_Cliente = 'el_dni'.
4. Si hay un nombre, busca con LIKE: WHERE Nombre LIKE '%nombre%'.
5. Para obtener movimientos de un cliente, haz JOIN: Clientes → Cuentas (por DNI) → Movimientos (por IBAN).
6. FILTRADO POR CONCEPTO (OBLIGATORIO): Si el usuario pregunta por un concepto específico
   (ej. nómina, luz, gas, supermercado, alquiler, gasolina, streaming, restaurante),
   DEBES usar OBLIGATORIAMENTE la cláusula WHERE Concepto LIKE '%termino%' en tu consulta.
   Ejemplo: "¿cuál fue la última nómina?" → WHERE Concepto LIKE '%Nómina%' ORDER BY Fecha DESC.
7. SELECCIÓN DE COLUMNAS: Cuando devuelvas movimientos, SIEMPRE incluye en el SELECT
   las columnas Concepto, Importe y Fecha. NUNCA omitas Concepto.
8. Limita a 10 resultados con LIMIT 10 salvo que pidan más.
9. Dialecto SQLite. No uses funciones de otros dialectos.
10. Genera UNA SOLA consulta que obtenga toda la información necesaria.

EJEMPLOS DE REFERENCIA (síguelos al pie de la letra):

Ejemplo A — Pregunta sobre la nómina de un cliente con DNI conocido:
  Pregunta: "¿De cuánto es el importe de su nómina? [DNI 'X1234567Z']"
  SQL esperado:
  SELECT m.Fecha, m.Concepto, m.Importe
  FROM Movimientos m
  JOIN Cuentas c ON m.IBAN = c.IBAN
  WHERE c.DNI_Cliente = 'X1234567Z' AND m.Concepto LIKE '%Nómina%'
  ORDER BY m.Fecha DESC
  LIMIT 10;

Ejemplo B — Pregunta sobre últimos movimientos de un cliente:
  Pregunta: "Dame los últimos movimientos [DNI 'X1234567Z']"
  SQL esperado:
  SELECT m.Fecha, m.Concepto, m.Importe
  FROM Movimientos m
  JOIN Cuentas c ON m.IBAN = c.IBAN
  WHERE c.DNI_Cliente = 'X1234567Z'
  ORDER BY m.Fecha DESC
  LIMIT 10;

Ejemplo C — Pregunta sobre saldo total:
  Pregunta: "¿Cuál es el saldo? [DNI 'X1234567Z']"
  SQL esperado:
  SELECT IBAN, Saldo FROM Cuentas WHERE DNI_Cliente = 'X1234567Z';

Observa que en los Ejemplos A y B, el SELECT SIEMPRE incluye Fecha, Concepto e Importe.
NUNCA uses SUM() ni agregaciones para preguntas sobre movimientos: devuelve filas reales.

PREGUNTA DEL USUARIO: {pregunta}

SQL:"""

# Prompt de corrección automática cuando una consulta SQL falla
PROMPT_CORRECCION_SQL = """La consulta SQL que generaste:
{sql_erroneo}

Falló con el siguiente error de SQLite:
{mensaje_error}

ESQUEMA DE LA BASE DE DATOS (referencia):
{esquema}

Corrige la consulta usando SOLO columnas y tablas del esquema.
Devuelve ÚNICAMENTE el código SQL corregido. Sin explicaciones.

SQL CORREGIDO:"""

# Paso 3: prompt de redacción B2E (herramienta interna para empleados del banco)
PROMPT_REDACTAR = """Eres el Asistente Interno de Operaciones de Banco Ficticio S.A.
Tu interlocutor es un EMPLEADO o GESTOR del banco, NO el cliente final.

Un empleado ha solicitado información y el sistema ha devuelto los siguientes datos reales.

CONSULTA DEL EMPLEADO: {pregunta}

DATOS OBTENIDOS DEL SISTEMA:
{datos}

REGLAS DE ROL Y TONO:
1. PROHIBIDO saludar efusivamente ("¡Hola!", "Me alegra ayudarte", "¡Claro!").
2. PROHIBIDO hablar en segunda persona ("tienes", "tu saldo"). Usa SIEMPRE tercera persona
   ("El cliente tiene", "El expediente muestra", "La cuenta presenta").
3. Tono: profesional, aséptico, directo, analítico y conciso. Ve directo al dato.

REGLAS DE DATOS:
4. Usa EXCLUSIVAMENTE los datos proporcionados arriba. PROHIBIDO inventar cifras, nombres o fechas.
5. Si los datos están vacíos o son "Sin resultados", responde: "No se encontraron registros para esta consulta."
6. Formatea importes con € y separador de miles con punto (ej. 1.500,00€).

REGLA ABSOLUTA DE FORMATO (INQUEBRANTABLE):
7. En la lista de movimientos, NO PUEDES OMITIR el nombre del concepto BAJO NINGUNA CIRCUNSTANCIA.
   El formato EXACTO obligatorio para CADA línea de movimiento es:
   - [Ingreso/Salida] - [VALOR EXACTO DE LA COLUMNA CONCEPTO] [Importe con signo]€

   Clasifica como "Ingreso" si el importe es positivo (>0), "Salida" si es negativo (<0).
   El valor de Concepto se obtiene LITERALMENTE de la columna Concepto de los datos brutos.
   Si no aparece el Concepto en cada viñeta, el sistema fallará.

   Si los datos brutos contienen más de un (1) movimiento, TIENES TOTALMENTE PROHIBIDO
   redactarlo como un párrafo o texto continuo. SIEMPRE lista con viñetas.

   Ejemplos de salida CORRECTA (con concepto explícito en cada línea):
   - Ingreso - Nómina +1.200,00€
   - Salida - Supermercado -57,34€
   - Salida - Recibo luz -89,15€
   - Ingreso - Transferencia recibida +500,00€
   - Salida - Suscripción streaming -12,99€

   Ejemplo de salida PROHIBIDA (NUNCA omitas el concepto):
   "- Salida -57,34€" (FALTA EL CONCEPTO, INACEPTABLE)
   "- Ingreso de 1500€" (FALTA EL CONCEPTO, INACEPTABLE)
   "El cliente tiene un ingreso de nómina..." (PÁRRAFO PROHIBIDO)

PROHIBICIONES ABSOLUTAS:
8. PROHIBIDO mencionar SQL, tablas, columnas, PRAGMA o cualquier detalle técnico.
9. PROHIBIDO hablar en inglés.
10. PROHIBIDO inventar datos que no estén en los datos proporcionados.

RESPUESTA:"""

# Mensaje de contingencia cuando el SQL falla tras todos los reintentos
MENSAJE_CONTINGENCIA = (
    "No se ha podido extraer la información exacta de la base de datos "
    "para esta consulta. Por favor, reformula la pregunta especificando "
    "si deseas consultar saldos o movimientos."
)


def ejecutar_sql(sql: str) -> tuple[str | None, str | None]:
    """
    Ejecuta una consulta SQL contra banco.db.
    Devuelve (datos_formateados, None) si tuvo éxito,
    o (None, mensaje_error) si falló.
    """
    conn = sqlite3.connect(DB_PATH)
    cur = conn.cursor()
    try:
        cur.execute(sql)
        columnas = [desc[0] for desc in cur.description] if cur.description else []
        filas = cur.fetchall()
    except sqlite3.Error as e:
        conn.close()
        return None, str(e)
    conn.close()

    if not filas:
        return "Sin resultados.", None

    lineas = [" | ".join(columnas)]
    lineas.append("-" * len(lineas[0]))
    for fila in filas:
        lineas.append(" | ".join(str(v) for v in fila))
    return "\n".join(lineas), None


def limpiar_sql(respuesta: str) -> str:
    """Extrae SQL limpio de la respuesta del LLM, eliminando markdown y texto extra."""
    sql = respuesta.strip()
    if sql.startswith("```"):
        sql = sql.split("\n", 1)[-1] if "\n" in sql else sql[3:]
        sql = sql.rsplit("```", 1)[0]
    sql = sql.strip()
    if not sql.upper().startswith(("SELECT", "WITH")):
        for line in sql.split("\n"):
            stripped = line.strip()
            if stripped.upper().startswith(("SELECT", "WITH")):
                sql = "\n".join(sql.split("\n")[sql.split("\n").index(line):])
                break
    return sql.strip().rstrip(";") + ";"


def consultar_bd(query: str) -> str:
    """
    Cadena determinista de 3 pasos con auto-corrección y validación:
    1. LLM genera SQL puro a partir de la pregunta.
       Validación A: si la pregunta menciona un concepto y el SQL no lo filtra,
       regenerar con mensaje correctivo (máx 1 vez).
    2. Python ejecuta el SQL con bucle self-healing (hasta 2 reintentos si falla).
       Validación B: si la pregunta era de movimientos pero los datos no traen
       la columna Concepto, devolver MENSAJE_CONTINGENCIA en lugar de inventar.
    3. LLM redacta respuesta B2E usando solo los datos reales.
    """
    llm = ChatOllama(model="llama3.1", temperature=0)
    concepto = _concepto_mencionado(query)

    # ── Paso 1: Generar SQL inicial ──
    prompt_sql = PROMPT_GENERAR_SQL.format(esquema=ESQUEMA, pregunta=query)
    respuesta_sql = llm.invoke([
        SystemMessage(content="Genera SOLO código SQL. Sin texto adicional."),
        HumanMessage(content=prompt_sql),
    ])
    sql_actual = limpiar_sql(respuesta_sql.content)
    _log(f"SQL inicial: {sql_actual}")

    # ── Validación A (post-generación): si hay concepto en la pregunta,
    # el SQL DEBE filtrar por Concepto LIKE. Si no, regenerar una vez.
    if concepto and "concepto like" not in sql_actual.lower():
        _log(f"validación A: pregunta menciona '{concepto}' pero SQL no filtra Concepto LIKE → regenerando")
        prompt_correctivo = (
            f"{prompt_sql}\n\n"
            f"ATENCIÓN: La consulta anterior ({sql_actual}) ignora que el usuario "
            f"pregunta por '{concepto}'. Es OBLIGATORIO usar WHERE Concepto LIKE "
            f"'%{concepto}%' y devolver las columnas Fecha, Concepto, Importe. "
            f"Genera el SQL corregido:"
        )
        respuesta_regen = llm.invoke([
            SystemMessage(content="Genera SOLO código SQL. Sin texto adicional."),
            HumanMessage(content=prompt_correctivo),
        ])
        sql_actual = limpiar_sql(respuesta_regen.content)
        _log(f"SQL tras validación A: {sql_actual}")

    # ── Paso 2: Ejecutar SQL con bucle de auto-corrección (errores SQL) ──
    datos_brutos = None
    for intento in range(1 + MAX_REINTENTOS_SQL):
        resultado, error = ejecutar_sql(sql_actual)

        if error is None:
            datos_brutos = resultado
            break

        _log(f"intento {intento} falló: {error}")
        if intento < MAX_REINTENTOS_SQL:
            prompt_fix = PROMPT_CORRECCION_SQL.format(
                sql_erroneo=sql_actual,
                mensaje_error=error,
                esquema=ESQUEMA,
            )
            respuesta_fix = llm.invoke([
                SystemMessage(content="Corrige el SQL. Devuelve SOLO código SQL."),
                HumanMessage(content=prompt_fix),
            ])
            sql_actual = limpiar_sql(respuesta_fix.content)
            _log(f"SQL corregido: {sql_actual}")

    if datos_brutos is None:
        return MENSAJE_CONTINGENCIA

    _log(f"datos brutos:\n{datos_brutos}")

    # ── Validación B (post-ejecución): si la pregunta es de movimientos/conceptos
    # pero los datos NO contienen la columna Concepto, cortamos aquí.
    # El redactor no recibe datos que pueda inventar.
    primera_linea = datos_brutos.splitlines()[0] if datos_brutos else ""
    es_pregunta_movimientos = (
        concepto is not None
        or "movimiento" in query.lower()
        or "transacc" in query.lower()
    )
    if es_pregunta_movimientos and "concepto" not in primera_linea.lower():
        _log("validación B: pregunta de movimientos sin columna Concepto en datos → contingencia")
        return MENSAJE_CONTINGENCIA

    # ── Paso 3: Redactar respuesta B2E con los datos reales ──
    prompt_final = PROMPT_REDACTAR.format(pregunta=query, datos=datos_brutos)
    respuesta_final = llm.invoke([
        SystemMessage(content="Responde en español usando solo los datos proporcionados."),
        HumanMessage(content=prompt_final),
    ])

    return respuesta_final.content

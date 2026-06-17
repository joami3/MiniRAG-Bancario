"""
Motor de Decisión: tools deterministas para evaluaciones numéricas.

El LLM se encarga de RECOPILAR operandos (datos transaccionales del cliente
y umbrales normativos extraídos de la documentación). Python se encarga de
COMPARAR y emitir el veredicto. Cero ambigüedad.

Justificación: llama3.1 8B falla con frecuencia en comparaciones numéricas
(ej. concluyó "NO CUMPLE" cuando 8,33% < 35%). La aritmética es trabajo de
Python, no del LLM.
"""

import re

from langchain_core.tools import tool


def _parse_numero(valor) -> float:
    """
    Convierte inputs sucios ('1.200€', '35%', '1.200,50€') en float.

    Reglas de parseo:
      - Si llega como int/float, se devuelve tal cual.
      - Si llega como str: elimina €, EUR, %, espacios. Detecta formato:
          * Europeo (coma decimal): punto = miles, coma = decimal.
          * Solo puntos en patrón 1-3 dígitos + grupos de 3 → miles.
          * En otro caso, interpreta el punto como decimal.
      - Si no se puede parsear, lanza ValueError.
    """
    if isinstance(valor, (int, float)):
        return float(valor)
    if not isinstance(valor, str):
        raise ValueError(f"Tipo no soportado: {type(valor).__name__}")

    s = valor.strip()
    for char in ("€", "EUR", "eur", "%", " ", "\t"):
        s = s.replace(char, "")
    s = s.strip()
    if not s:
        raise ValueError("Cadena vacía")

    if "," in s:
        # Formato europeo: punto = separador de miles, coma = decimal
        s = s.replace(".", "").replace(",", ".")
    else:
        # Solo puntos: si encaja en patrón de separador de miles, normalizar
        # Ej: "1.200" (1k miles) o "1.234.567" (millones), pero NO "1.2" (decimal)
        if re.fullmatch(r"-?\d{1,3}(?:\.\d{3})+", s):
            s = s.replace(".", "")
    return float(s)


@tool
def tool_evaluar_ratio(
    valor_cliente: str,
    cuota_propuesta: str,
    umbral_porcentaje: str,
    concepto: str = "ratio cuota/ingresos",
) -> str:
    """Calcula un ratio y emite veredicto CUMPLE/NO CUMPLE de forma determinista.

    USAR SIEMPRE que la pregunta requiera comparar una cifra del cliente con un
    umbral o porcentaje normativo (ratio cuota/ingresos, LTV, capacidad de pago,
    scoring sobre límite, etc.). Esta herramienta hace la aritmética y la
    comparación en Python: el veredicto que devuelve es la verdad final y NO
    debe ser contradicho ni reinterpretado.

    Args:
      valor_cliente: cifra base del cliente (ej. nómina mensual neta en euros).
                     Acepta números limpios (1200) o strings con simbolos ("1.200€").
      cuota_propuesta: cifra a evaluar (ej. cuota hipotecaria propuesta).
      umbral_porcentaje: porcentaje máximo según normativa (35 para 35%).
      concepto: etiqueta descriptiva del ratio (opcional).

    Returns:
      Bloque de texto con el cálculo paso a paso y veredicto inequívoco.
    """
    # Parseo defensivo de cada operando
    try:
        v = _parse_numero(valor_cliente)
    except (ValueError, TypeError) as e:
        return (
            f"Datos no numéricos: valor_cliente={valor_cliente!r}. "
            f"No se puede calcular el ratio. ({e})"
        )
    try:
        c = _parse_numero(cuota_propuesta)
    except (ValueError, TypeError) as e:
        return (
            f"Datos no numéricos: cuota_propuesta={cuota_propuesta!r}. "
            f"No se puede calcular el ratio. ({e})"
        )
    try:
        u = _parse_numero(umbral_porcentaje)
    except (ValueError, TypeError) as e:
        return (
            f"Datos no numéricos: umbral_porcentaje={umbral_porcentaje!r}. "
            f"No se puede calcular el ratio. ({e})"
        )

    if v <= 0:
        return (
            f"Datos insuficientes: el valor del cliente recibido ({v:.2f}) "
            f"no es positivo. No es posible calcular el ratio {concepto} ni "
            "emitir un veredicto."
        )

    # Cálculo y comparación: ÚNICAMENTE Python. <= es inclusivo en el límite.
    ratio = (c / v) * 100.0
    cumple = ratio <= u
    veredicto = "CUMPLE" if cumple else "NO CUMPLE"

    return (
        f"Evaluación del ratio {concepto}:\n"
        f"- Valor del cliente: {v:.2f}€\n"
        f"- Cuota propuesta: {c:.2f}€\n"
        f"- Ratio calculado: {ratio:.2f}%\n"
        f"- Umbral máximo según política: {u:.2f}%\n"
        f"- Veredicto: {veredicto}"
    )

# 🏦 Asistente Bancario IA

**PoC de agente autónomo con RAG + Text-to-SQL ejecutado 100% en local.**

Un chatbot bancario B2E (*business-to-employee*) que decide de forma autónoma si consultar documentación interna (RAG) o la base de datos transaccional (SQL) para responder preguntas de empleados y gestores, sin exponer ningún dato a servicios externos.

---

## ✨ Características principales

- **Agente orquestador multi-paso** — router determinista por palabras clave con fallback a `AgentExecutor` para preguntas compuestas que requieren combinar datos transaccionales con normativa.
- **Motor RAG multi-tenant** — indexación de PDFs (contratos, política de riesgos, vidas laborales) en ChromaDB con filtrado por metadatos LOPD: sin DNI solo se recuperan documentos públicos; con DNI se añaden los privados de ese cliente.
- **Motor SQL con auto-corrección** — pipeline Text-to-SQL de 3 pasos: generación → ejecución con bucle de self-healing (hasta 2 reintentos) → redacción B2E. Incluye validación post-generación que fuerza el filtrado por `Concepto LIKE` cuando la pregunta menciona un tipo de movimiento.
- **Motor de decisión determinista** — evaluaciones numéricas (ratio cuota/ingresos, LTV, scoring) calculadas en Python, no por el LLM, para eliminar errores aritméticos del modelo.
- **Validación anti-alucinación** — tras cada respuesta compuesta, compara los porcentajes citados como normativos con las salidas reales de las herramientas; si hay discrepancia, regenera la síntesis con un prompt correctivo.
- **Privacidad total** — Ollama corre en local, SQLite en local, ChromaDB en local. Cero llamadas a APIs externas.

---

## 🏗️ Arquitectura

```
┌─────────────────────────────────────────────┐
│            Streamlit · app.py               │
│   Chat · selector de cliente · historial    │
└───────────────────┬─────────────────────────┘
                    │
┌───────────────────▼─────────────────────────┐
│         agente_orquestador.py               │
│  Router determinista → AgentExecutor        │
│  Validación anti-alucinación de porcentajes │
└──────┬────────────┬───────────────┬─────────┘
       │            │               │
┌──────▼──────┐ ┌───▼───────┐ ┌────▼──────────┐
│ motor_rag   │ │ motor_sql │ │ motor_decision │
│  ChromaDB   │ │ Text-to-  │ │  Evaluación    │
│  + filtrado │ │ SQL self- │ │  determinista  │
│  LOPD       │ │ healing   │ │  (Python puro) │
└──────┬──────┘ └───┬───────┘ └────────────────┘
       │            │
┌──────▼──────┐ ┌───▼───────┐ ┌────────────────┐
│  ChromaDB   │ │  SQLite   │ │ Ollama local   │
│  + PDFs     │ │  banco.db │ │ llama3.1 8B    │
└─────────────┘ └───────────┘ └────────────────┘
```

### Flujo de enrutamiento

1. **Pregunta compuesta** (keywords SQL + RAG) → `AgentExecutor` razona en varios pasos llamando a ambas herramientas en secuencia.
2. **Pregunta simple SQL** → atajo directo a `motor_sql` (preserva el formato de viñetas).
3. **Pregunta simple RAG** → atajo directo a `motor_rag`.
4. **Pregunta ambigua** → `AgentExecutor` como fallback.

---

## 🗂️ Estructura del proyecto

```
├── app.py                  # Interfaz Streamlit
├── agente_orquestador.py   # Agente LangChain + lógica de enrutamiento
├── motor_rag.py            # RAG con ChromaDB + filtrado LOPD
├── motor_sql.py            # Text-to-SQL con auto-corrección
├── motor_decision.py       # Herramienta determinista de evaluación numérica
├── generar_datos.py        # Genera banco.db y PDFs sintéticos
├── arrancar.py             # Lanzador con parche SSL para Windows
├── requirements.txt
└── .gitignore
```

Los directorios `banco.db`, `chroma_db/` y `documentos_sinteticos/` se generan en local y están excluidos del repositorio.

---

## 🚀 Instalación y uso

### Requisitos previos

- Python 3.11+
- [Ollama](https://ollama.com) con el modelo `llama3.1` descargado

```bash
ollama pull llama3.1
ollama serve          # En una terminal aparte
```

### Instalación

```bash
git clone https://github.com/tu-usuario/asistente-bancario-ia
cd asistente-bancario-ia
pip install -r requirements.txt
```

### Inicialización (solo la primera vez)

```bash
python generar_datos.py
```

Genera `banco.db` con 5 clientes sintéticos y los PDFs de documentación bancaria en `documentos_sinteticos/`. El índice ChromaDB se construye automáticamente en el primer arranque.

### Ejecución

```bash
# Opción A — estándar
streamlit run app.py

# Opción B — con parche SSL para Windows
python arrancar.py
```

Abre `http://localhost:8501` en el navegador.

---

## 💬 Ejemplos de consultas

| Pregunta | Ruta | Comportamiento |
|---|---|---|
| *"¿Cuál es el saldo de este cliente?"* | SQL | Consulta `banco.db` y devuelve IBAN + saldo |
| *"¿Cuáles son sus últimos movimientos?"* | SQL | Devuelve lista con Concepto, Importe y Fecha |
| *"¿Qué dice la política de riesgos sobre el ratio cuota/ingresos?"* | RAG | Recupera el fragmento relevante del PDF |
| *"¿Con su nómina podría optar a una hipoteca de 800€/mes?"* | SQL + RAG + Ratio | Obtiene la nómina, consulta el umbral del 35% y calcula el ratio en Python |
| *"Dame su vida laboral"* | RAG (privado) | Solo funciona si hay un cliente seleccionado; aplica el filtro LOPD |

---

## 🔧 Variables de entorno (debug)

```bash
# Logging detallado de cada motor
set DEBUG_RAG=1      # Muestra fragmentos recuperados y filtros aplicados
set DEBUG_SQL=1      # Muestra SQL generado, reintentos y datos brutos
set DEBUG_ROUTER=1   # Muestra la decisión de enrutamiento y validación de porcentajes
```

---

## 🛡️ Consideraciones de privacidad (LOPD)

- Los documentos de vida laboral (`vida_laboral_{DNI}.pdf`) se indexan con `alcance: privado` y `dni: {DNI}`.
- Sin cliente seleccionado, el retriever filtra `alcance = "publico"` y nunca devuelve datos personales.
- Con cliente seleccionado, el filtro es `(alcance = "publico") OR (alcance = "privado" AND dni = "{DNI}")`.
- El LLM nunca recibe documentos de terceros: el aislamiento es a nivel de metadatos en ChromaDB, antes de construir el prompt.

---

## 🧰 Stack técnico

| Componente | Tecnología |
|---|---|
| Interfaz | Streamlit |
| Agente | LangChain AgentExecutor + tool calling |
| LLM | Ollama · llama3.1 8B (local) |
| RAG | ChromaDB + `all-MiniLM-L6-v2` (HuggingFace) |
| Base de datos | SQLite |
| PDFs | fpdf2 + PyPDF |
| Datos sintéticos | Faker (locale `es_ES`) |

---

## 📄 Licencia

MIT — libre para uso, modificación y distribución.

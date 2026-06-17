"""
Script de inicialización: genera datos sintéticos para la PoC del Asistente Bancario.
- Base de datos SQLite con clientes, cuentas y movimientos.
- PDFs sintéticos que simulan documentos bancarios.
"""

import os
import sqlite3
import random
from datetime import datetime, timedelta

from faker import Faker
from fpdf import FPDF

fake = Faker("es_ES")
random.seed(42)
Faker.seed(42)

DB_PATH = "banco.db"
DOCS_DIR = "documentos_sinteticos"


# ──────────────────────────────────────────────
# 1. Generación de la base de datos SQLite
# ──────────────────────────────────────────────
def crear_base_de_datos():
    """Crea banco.db con las tablas Clientes, Cuentas y Movimientos."""
    if os.path.exists(DB_PATH):
        os.remove(DB_PATH)

    conn = sqlite3.connect(DB_PATH)
    cur = conn.cursor()

    cur.execute("""
        CREATE TABLE Clientes (
            DNI TEXT PRIMARY KEY,
            Nombre TEXT NOT NULL
        )
    """)

    cur.execute("""
        CREATE TABLE Cuentas (
            IBAN TEXT PRIMARY KEY,
            Saldo REAL NOT NULL,
            DNI_Cliente TEXT NOT NULL,
            FOREIGN KEY (DNI_Cliente) REFERENCES Clientes(DNI)
        )
    """)

    cur.execute("""
        CREATE TABLE Movimientos (
            ID INTEGER PRIMARY KEY AUTOINCREMENT,
            IBAN TEXT NOT NULL,
            Fecha TEXT NOT NULL,
            Importe REAL NOT NULL,
            Concepto TEXT NOT NULL,
            FOREIGN KEY (IBAN) REFERENCES Cuentas(IBAN)
        )
    """)

    # Insertar 5 clientes con datos realistas
    clientes = []
    for _ in range(5):
        dni = fake.unique.nie()
        nombre = fake.name()
        clientes.append((dni, nombre))
        cur.execute("INSERT INTO Clientes VALUES (?, ?)", (dni, nombre))

    # Crear 1-2 cuentas por cliente
    conceptos = [
        "Nómina", "Alquiler", "Supermercado", "Transferencia recibida",
        "Recibo luz", "Recibo gas", "Suscripción streaming",
        "Compra online", "Restaurante", "Gasolina",
    ]

    for dni, _ in clientes:
        num_cuentas = random.randint(1, 2)
        for _ in range(num_cuentas):
            iban = fake.iban()
            saldo = round(random.uniform(500, 50000), 2)
            cur.execute("INSERT INTO Cuentas VALUES (?, ?, ?)", (iban, saldo, dni))

            # Entre 3 y 8 movimientos por cuenta
            fecha_base = datetime(2025, 1, 1)
            for _ in range(random.randint(3, 8)):
                fecha = fecha_base + timedelta(days=random.randint(0, 180))
                importe = round(random.uniform(-2000, 3000), 2)
                concepto = random.choice(conceptos)
                cur.execute(
                    "INSERT INTO Movimientos (IBAN, Fecha, Importe, Concepto) VALUES (?, ?, ?, ?)",
                    (iban, fecha.strftime("%Y-%m-%d"), importe, concepto),
                )

    conn.commit()

    # Devolver la lista de clientes para generar sus PDFs personales
    conn2 = sqlite3.connect(DB_PATH)
    cur2 = conn2.cursor()
    cur2.execute("SELECT DNI, Nombre FROM Clientes")
    lista = cur2.fetchall()
    conn2.close()

    conn.close()
    print(f"Base de datos '{DB_PATH}' creada con 5 clientes.")
    return lista


# ──────────────────────────────────────────────
# 2. Generación de documentos PDF sintéticos
# ──────────────────────────────────────────────
def crear_pdfs(clientes=None):
    """Genera 3 PDFs públicos del banco + 1 vida laboral por cliente (LOPD)."""
    os.makedirs(DOCS_DIR, exist_ok=True)

    documentos = [
        {
            "archivo": "contrato_hipotecario_tipo_fijo.pdf",
            "titulo": "Contrato de Préstamo Hipotecario a Tipo Fijo",
            "contenido": (
                "CONTRATO DE PRÉSTAMO HIPOTECARIO A TIPO FIJO\n\n"
                "Artículo 1. Objeto del contrato\n"
                "El presente contrato tiene por objeto regular las condiciones del préstamo "
                "hipotecario concedido por Banco Ficticio S.A. al cliente prestatario.\n\n"
                "Artículo 2. Capital prestado y plazo\n"
                "El capital máximo concedido será de 300.000 euros, con un plazo de amortización "
                "de hasta 30 años. La cuota mensual se calculará mediante el sistema francés "
                "de amortización.\n\n"
                "Artículo 3. Tipo de interés\n"
                "El tipo de interés nominal fijo será del 2,75% anual (TAE 3,10%). Este tipo "
                "se mantendrá invariable durante toda la vida del préstamo. No se aplicarán "
                "cláusulas suelo ni techo.\n\n"
                "Artículo 4. Comisiones\n"
                "- Comisión de apertura: 0,50% sobre el capital prestado.\n"
                "- Comisión por amortización anticipada parcial: 0,25% los primeros 10 años, "
                "0% a partir del undécimo año.\n"
                "- Comisión por amortización anticipada total: 0,15% durante toda la vida del préstamo.\n\n"
                "Artículo 5. Seguros obligatorios\n"
                "El prestatario deberá contratar un seguro de hogar y un seguro de vida que cubra "
                "al menos el capital pendiente. El banco ofrece productos vinculados con bonificación "
                "de 0,10% en el tipo de interés.\n\n"
                "Artículo 6. Incumplimiento\n"
                "En caso de impago de tres cuotas consecutivas, el banco podrá declarar el vencimiento "
                "anticipado del préstamo conforme a la Ley 5/2019 reguladora de los contratos de "
                "crédito inmobiliario."
            ),
        },
        {
            "archivo": "politica_riesgos_credito.pdf",
            "titulo": "Política de Gestión de Riesgos de Crédito",
            "contenido": (
                "POLÍTICA DE GESTIÓN DE RIESGOS DE CRÉDITO - BANCO FICTICIO S.A.\n\n"
                "1. Introducción\n"
                "Esta política establece los principios y procedimientos para la evaluación, "
                "concesión y seguimiento de operaciones de crédito del banco.\n\n"
                "2. Criterios de admisión\n"
                "Para la concesión de créditos se evaluarán los siguientes factores:\n"
                "- Capacidad de pago: la cuota mensual no debe superar el 35% de los ingresos "
                "netos mensuales del solicitante.\n"
                "- Estabilidad laboral: se requiere un mínimo de 12 meses de antigüedad en el "
                "empleo actual para asalariados, y 24 meses de actividad continuada para autónomos.\n"
                "- Historial crediticio: se consultará la Central de Información de Riesgos del "
                "Banco de España (CIRBE).\n"
                "- Ratio LTV (Loan-to-Value): no se financiará más del 80% del valor de tasación "
                "para vivienda habitual, ni más del 60% para segunda vivienda.\n\n"
                "3. Clasificación de riesgo\n"
                "Los clientes se clasifican en las siguientes categorías:\n"
                "- Riesgo bajo (scoring > 750): aprobación automática hasta 50.000 euros.\n"
                "- Riesgo medio (scoring 500-750): requiere aprobación del comité de riesgos.\n"
                "- Riesgo alto (scoring < 500): operación denegada salvo aportación de garantías "
                "adicionales equivalentes al 150% del capital solicitado.\n\n"
                "4. Seguimiento y provisiones\n"
                "Las operaciones se revisarán trimestralmente. Se aplicarán provisiones según "
                "la normativa del Banco de España: 0,5% para riesgo normal, 5% para riesgo "
                "subestándar y 25% para riesgo dudoso."
            ),
        },
        {
            "archivo": "condiciones_cuenta_corriente.pdf",
            "titulo": "Condiciones Generales de Cuenta Corriente",
            "contenido": (
                "CONDICIONES GENERALES DE LA CUENTA CORRIENTE - BANCO FICTICIO S.A.\n\n"
                "1. Apertura de cuenta\n"
                "Para la apertura de una cuenta corriente se requiere ser mayor de edad y presentar "
                "DNI/NIE en vigor. Los no residentes deberán aportar además certificado de no "
                "residencia fiscal.\n\n"
                "2. Mantenimiento y comisiones\n"
                "- Comisión de mantenimiento: 0 euros si se domicilia una nómina superior a 800 euros "
                "mensuales o se mantiene un saldo medio trimestral superior a 3.000 euros. En caso "
                "contrario, la comisión será de 5 euros mensuales.\n"
                "- Comisión por transferencia nacional (SEPA): gratuita.\n"
                "- Comisión por transferencia internacional: 0,40% con un mínimo de 12 euros.\n"
                "- Comisión por descubierto: 4,5% TAE sobre el saldo negativo, con un mínimo de "
                "15 euros por descubierto.\n\n"
                "3. Tarjetas asociadas\n"
                "Cada cuenta corriente incluye una tarjeta de débito gratuita. Las tarjetas de "
                "crédito tienen un coste anual de 40 euros, bonificable al 100% si se realizan "
                "más de 12 operaciones de compra al trimestre.\n\n"
                "4. Protección al cliente\n"
                "Los depósitos están garantizados por el Fondo de Garantía de Depósitos de "
                "Entidades de Crédito hasta un máximo de 100.000 euros por titular y entidad.\n\n"
                "5. Cancelación\n"
                "El cliente puede cancelar la cuenta en cualquier momento sin penalización, "
                "siempre que el saldo sea cero y no existan operaciones pendientes de liquidar."
            ),
        },
    ]

    for doc in documentos:
        pdf = FPDF()
        pdf.add_page()
        pdf.set_auto_page_break(auto=True, margin=20)

        # Título centrado
        pdf.set_font("Helvetica", "B", 16)
        pdf.multi_cell(0, 10, doc["titulo"], align="C")
        pdf.ln(10)

        # Cuerpo del documento (Pasamos el bloque entero de una sola vez)
        pdf.set_font("Helvetica", "", 11)
        pdf.multi_cell(0, 6, doc["contenido"])

        ruta = os.path.join(DOCS_DIR, doc["archivo"])
        pdf.output(ruta)
        print(f"  PDF generado con éxito: {ruta}")

    # Generar un PDF de Vida Laboral personal por cada cliente (datos privados LOPD)
    if clientes:
        empresas = [
            "TechNova Solutions S.L.", "Grupo Meridian S.A.", "Ibérica Digital S.L.",
            "Consultores Asociados S.A.", "Logística Avanzada S.L.",
        ]
        for i, (dni, nombre) in enumerate(clientes):
            dias_cotizados = random.randint(1000, 5000)
            empresa = empresas[i % len(empresas)]

            contenido = (
                f"INFORME DE VIDA LABORAL\n\n"
                f"Documento confidencial - Protegido por LOPD\n\n"
                f"Cliente: {nombre}\n"
                f"DNI: {dni}\n\n"
                f"Resumen de cotizaciones:\n"
                f"- Días totales cotizados: {dias_cotizados}\n"
                f"- Empresa actual: {empresa}\n"
                f"- Tipo de contrato: Indefinido a jornada completa\n"
                f"- Grupo de cotización: 01 - Ingenieros y Licenciados\n"
                f"- Base de cotización mensual: {random.randint(1800, 4500)},00 euros\n\n"
                f"Historial de empresas:\n"
                f"- {empresa} (desde 2019 - actualidad): Contrato indefinido\n"
                f"- Servicios Generales Iberia S.L. (2016-2019): Contrato temporal\n"
                f"- Prácticas Universitarias CEU (2015-2016): Convenio de prácticas\n\n"
                f"Este informe ha sido generado automáticamente por la Tesorería General "
                f"de la Seguridad Social a efectos internos del banco."
            )

            pdf = FPDF()
            pdf.add_page()
            pdf.set_auto_page_break(auto=True, margin=20)
            pdf.set_font("Helvetica", "B", 16)
            pdf.multi_cell(0, 10, "Informe de Vida Laboral", align="C")
            pdf.ln(10)
            pdf.set_font("Helvetica", "", 11)
            pdf.multi_cell(0, 6, contenido)

            archivo = f"vida_laboral_{dni}.pdf"
            ruta = os.path.join(DOCS_DIR, archivo)
            pdf.output(ruta)
            print(f"  PDF privado generado: {ruta}")


# ──────────────────────────────────────────────
# 3. Ejecución principal del script
# ──────────────────────────────────────────────
if __name__ == "__main__":
    print("=== Iniciando la generación de datos sintéticos ===")
    clientes = crear_base_de_datos()
    crear_pdfs(clientes)
    print("=== Proceso completado con éxito ===")
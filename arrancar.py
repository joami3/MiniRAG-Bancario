import ssl
import sys

# 1. Guardamos la función original de seguridad de Python
_original_load_default_certs = ssl.SSLContext.load_default_certs

# 2. Creamos un parche que ignora el error si un certificado de Windows está roto
def parche_load_default_certs(self, purpose=ssl.Purpose.SERVER_AUTH):
    try:
        _original_load_default_certs(self, purpose)
    except ssl.SSLError:
        pass # Si salta el error ASN1, lo silenciamos y seguimos

# 3. Aplicamos el parche al sistema
ssl.SSLContext.load_default_certs = parche_load_default_certs

# 4. Ahora sí, arrancamos Streamlit de forma segura
from streamlit.web.cli import main

if __name__ == "__main__":
    # Esto simula escribir "streamlit run app.py" en la consola
    sys.argv = ["streamlit", "run", "app.py"]
    sys.exit(main())
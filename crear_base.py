"""Crea bar.db desde cero: estructura + datos de prueba + mejoras + una noche abierta de demostración.
Uso:  python crear_base.py
"""
import sqlite3
from pathlib import Path

carpeta = Path(__file__).parent
base = carpeta / "bar.db"

if base.exists():
    # Antes de borrar, una copia de seguridad (por si había datos reales).
    from datetime import datetime
    copias = carpeta / "copias"
    copias.mkdir(exist_ok=True)
    nombre = datetime.now().strftime("bar_%Y-%m-%d_%H-%M-%S") + "_antes-de-borrar.db"
    origen, destino = sqlite3.connect(base), sqlite3.connect(copias / nombre)
    origen.backup(destino)
    origen.close(); destino.close()
    print(f"Copia de lo anterior guardada en copias/{nombre}")
    base.unlink()  # empezamos de cero

conexion = sqlite3.connect(base)
for archivo in ["schema.sql", "datos_prueba.sql", "mejoras.sql", "demo_noche_abierta.sql"]:
    conexion.executescript((carpeta / archivo).read_text(encoding="utf-8"))
    print(f"Ejecutado: {archivo}")
# Usuarios de la demo (para mostrarla): el encargado entra con "demo1234"
# y todo el personal con el PIN 1111. En el bar de verdad, cada uno pone el suyo.
from werkzeug.security import generate_password_hash
conexion.execute("INSERT INTO administradores (nombre, clave_hash) VALUES (?, ?)",
                 ("Encargado", generate_password_hash("demo1234")))
conexion.execute("UPDATE empleados SET pin_hash = ?", (generate_password_hash("1111"),))
conexion.commit()
conexion.close()
print("Listo: bar.db creada")
print("Usuarios de la demo: Encargado -> contraseña demo1234 · personal -> PIN 1111")

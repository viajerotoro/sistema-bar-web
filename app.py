"""
BAR REFERENCIA - app web tipo Fudo, hecha con Flask + SQLite.

Es una app de REFERENCIA: sirve para ver cómo se resuelve cada pantalla
y después armar SISTEMA-BAR con tu propio estilo.

Cómo se usa:
    1. pip install flask          (una sola vez)
    2. python crear_base.py       (crea bar.db con datos de prueba)
    3. python app.py              (prende la app)
    4. Abrir http://localhost:5000 en el navegador
"""
import math
import os
import secrets
import socket
import threading
import sqlite3
from datetime import date, datetime, timedelta
from pathlib import Path

from flask import (Flask, abort, flash, g, jsonify, redirect, render_template, request,
                   send_from_directory, session, url_for)
from werkzeug.security import check_password_hash, generate_password_hash

app = Flask(__name__)
# Si se cambia una pantalla (templates/), se usa la nueva sin tener que reiniciar el sistema.
app.config["TEMPLATES_AUTO_RELOAD"] = True


def clave_secreta():
    """Flask la necesita para los mensajes "flash". Se genera una sola vez, al azar,
    y se guarda en secreto.txt (así no queda escrita en el código)."""
    archivo = Path(__file__).parent / "secreto.txt"
    if not archivo.exists():
        archivo.write_text(secrets.token_hex(32))
    return archivo.read_text().strip()


app.secret_key = clave_secreta()
app.config["PERMANENT_SESSION_LIFETIME"] = timedelta(hours=14)   # una noche larga
app.config["SESSION_COOKIE_SAMESITE"] = "Lax"
RUTA_BASE = Path(__file__).parent / "bar.db"


# ---------------------------------------------------------------
# Conexión a la base
# ---------------------------------------------------------------
# Flask atiende cada visita (cada "request") por separado.
# Abrimos una conexión por visita y la cerramos al terminar.
# `g` es un lugar donde Flask nos deja guardar cosas durante esa visita.

def abrir_base():
    """Abre bar.db SIN crearla: si el archivo no existe, da error en vez de dejar un bar.db vacío
    (que después trababa a iniciar.bat, porque "ya existía")."""
    ruta = Path(RUTA_BASE).resolve()
    return sqlite3.connect(ruta.as_uri() + "?mode=rw", uri=True, timeout=10)


def obtener_db():
    if "db" not in g:
        g.db = abrir_base()
        g.db.row_factory = sqlite3.Row      # filas que se leen por nombre: fila["nombre"]
        g.db.execute("PRAGMA foreign_keys = ON")
    return g.db


@app.teardown_appcontext
def cerrar_db(error):
    db = g.pop("db", None)
    if db is not None:
        db.close()


# ---------------------------------------------------------------
# Ayudas para las plantillas (templates)
# ---------------------------------------------------------------

@app.template_filter("plata")
def formato_plata(numero):
    """460300 -> $460.300  (lo que hiciste en reportes.py, pero como filtro)."""
    numero = int(numero or 0)
    signo = "-" if numero < 0 else ""
    return signo + "$" + f"{abs(numero):,}".replace(",", ".")


@app.template_filter("miles")
def formato_miles(numero):
    """30000 -> 30.000 (sin el signo $, para los campos donde se escribe)."""
    return f"{int(numero or 0):,}".replace(",", ".")


@app.template_filter("fecha")
def formato_fecha(texto):
    """'2026-12-01' -> '01/12/2026'."""
    return datetime.strptime(texto, "%Y-%m-%d").strftime("%d/%m/%Y")


def minutos_desde(hora_texto):
    """Cuántos minutos pasaron desde una hora guardada como '2026-12-01 21:30:00'."""
    hora = datetime.strptime(hora_texto, "%Y-%m-%d %H:%M:%S")
    return int((datetime.now() - hora).total_seconds() // 60)


def turno_abierto():
    """El turno abierto es el que todavía no tiene hora_fin (igual que en tu sistema.py)."""
    return obtener_db().execute(
        "SELECT * FROM turnos WHERE hora_fin IS NULL ORDER BY id DESC LIMIT 1"
    ).fetchone()


# ---------------------------------------------------------------
# Pantalla 1: SALÓN
# ---------------------------------------------------------------

# =====================================================================
# USUARIOS Y PERMISOS
#   ADMINISTRADORES (jefe, encargado, desarrollador): entran con contraseña,
#   ven TODO y pueden entrar a cualquier hora.
#   PERSONAL (mozos, bartenders, cocina): entran con su PIN de 4 números y SOLO
#   mientras hay un turno abierto. Ven el salón, las mesas, la carta, la cocina y la barra.
#   No cobran, no ven plata del turno, ni sueldos, ni cierres, ni el historial.
# =====================================================================
PANTALLAS_DEL_PERSONAL = {
    "salon", "ver_mesa", "ver_pedido", "agregar_a_mesa", "agregar_a_pedido",
    "abrir_cuenta_cliente", "nombre_de_cuenta", "cambiar_personas", "otro_igual",
    "enviar_comanda", "poner_nota", "quitar_de_pedido", "mover_pedido", "sumar_mesa",
    "soltar_mesa", "cocina", "barra", "marcar_listo", "alertas", "conectar", "salir",
}
PANTALLAS_SIN_ENTRAR = {"entrar", "primera_vez", "static"}
# Protección del PIN (4 números = 10.000 combinaciones, hay que frenar al que prueba):
#  - Por persona Y celular: 5 errores -> ese celular espera 2 minutos para esa persona.
#    (Cuenta por celular: alguien que pone mal la contraseña del encargado a propósito
#     NO deja afuera al encargado en su propio celular.)
#  - Por celular, sumando todos los nombres: 10 errores en 15 minutos -> ese celular
#    queda bloqueado, y cada vez que vuelve a pasar espera el doble (15, 30, 60 min...).
#  - En total, de todos los celulares: más de 40 errores en una hora -> se avisa en la pantalla.
INTENTOS_PERMITIDOS = 5
MINUTOS_DE_BLOQUEO = 2
ERRORES_POR_CELULAR = 10
MINUTOS_VENTANA_CELULAR = 15
intentos_fallidos = {}           # (tipo, id, ip) -> [cantidad, hora del último intento]
errores_por_ip = {}              # ip -> [horas de los errores]
castigos_por_ip = {}             # ip -> (veces que se bloqueó, hasta cuándo)
errores_totales = []             # horas de todos los errores


def hay_administradores():
    return obtener_db().execute("SELECT 1 FROM administradores WHERE activo = 1").fetchone() is not None


@app.before_request
def pedir_usuario():
    """Antes de cada pantalla: ¿quién es? ¿puede ver esto? ¿a esta hora?"""
    g.usuario = None
    if request.endpoint in PANTALLAS_SIN_ENTRAR:
        return None
    if not hay_administradores():
        return redirect(url_for("primera_vez"))

    tipo, id_ = session.get("tipo"), session.get("id")
    db = obtener_db()
    if tipo == "admin":
        fila = db.execute("SELECT id, nombre FROM administradores WHERE id = ? AND activo = 1", (id_,)).fetchone()
    elif tipo == "personal":
        fila = db.execute("SELECT id, nombre FROM empleados WHERE id = ? AND activo = 1", (id_,)).fetchone()
    else:
        fila = None
    if fila is None:
        se_dio_de_baja = tipo is not None      # tenía sesión pero ya no existe (dado de baja)
        session.clear()
        return no_puede_entrar("Tu usuario ya no está activo." if se_dio_de_baja else None)
    g.usuario = {"tipo": tipo, "id": fila["id"], "nombre": fila["nombre"], "admin": tipo == "admin"}

    if not g.usuario["admin"]:
        if turno_abierto() is None:            # fuera del turno, el personal no entra
            session.clear()
            g.usuario = None
            return no_puede_entrar("El turno está cerrado. Vas a poder entrar cuando lo abran.")
        if request.endpoint not in PANTALLAS_DEL_PERSONAL:
            flash("🔒 Esa parte es solo para el encargado.", "error")
            return redirect(url_for("salon"))
    return None


def no_puede_entrar(mensaje):
    if request.endpoint == "alertas":          # el aviso de cocina pregunta solo: que no reciba HTML
        return jsonify([]), 401
    if mensaje:
        flash(mensaje, "error")
    return redirect(url_for("entrar"))


@app.context_processor
def usuario_en_las_pantallas():
    return {"usuario": g.get("usuario")}


def ip_del_celular():
    return request.remote_addr or "?"


def minutos_de_espera(clave):
    """0 si puede intentar; si no, cuántos minutos le faltan."""
    ahora = datetime.now().timestamp()
    ip = clave[2]
    veces, hasta = castigos_por_ip.get(ip, (0, 0))
    if hasta > ahora:
        return math.ceil((hasta - ahora) / 60)
    cant, ultima = intentos_fallidos.get(clave, (0, 0))
    if cant >= INTENTOS_PERMITIDOS and ahora - ultima < MINUTOS_DE_BLOQUEO * 60:
        return math.ceil((MINUTOS_DE_BLOQUEO * 60 - (ahora - ultima)) / 60)
    if cant >= INTENTOS_PERMITIDOS:
        intentos_fallidos.pop(clave, None)     # ya pasó la espera
    return 0


def fallo(clave):
    ahora = datetime.now().timestamp()
    cant, _ = intentos_fallidos.get(clave, (0, 0))
    intentos_fallidos[clave] = (cant + 1, ahora)
    ip = clave[2]
    recientes = [t for t in errores_por_ip.get(ip, []) if ahora - t < MINUTOS_VENTANA_CELULAR * 60] + [ahora]
    errores_por_ip[ip] = recientes
    if len(recientes) >= ERRORES_POR_CELULAR:
        veces, _ = castigos_por_ip.get(ip, (0, 0))
        castigos_por_ip[ip] = (veces + 1, ahora + MINUTOS_VENTANA_CELULAR * 60 * 2 ** veces)
        errores_por_ip[ip] = []
    errores_totales.append(ahora)
    del errores_totales[:-500]


def muchos_errores_en_la_ultima_hora():
    ahora = datetime.now().timestamp()
    return sum(1 for t in errores_totales if ahora - t < 3600) > 40


@app.route("/entrar", methods=["GET", "POST"])
def entrar():
    db = obtener_db()
    if not hay_administradores():
        return redirect(url_for("primera_vez"))
    tipo = request.values.get("tipo")
    id_ = request.values.get("id", type=int)

    if request.method == "POST" and tipo in ("admin", "personal") and id_:
        clave_intentos = (tipo, id_, ip_del_celular())
        tabla, campo = ("administradores", "clave_hash") if tipo == "admin" else ("empleados", "pin_hash")
        fila = db.execute(f"SELECT id, nombre, {campo} AS hash FROM {tabla} WHERE id = ? AND activo = 1",
                          (id_,)).fetchone()
        escrito = request.form.get("clave", "")
        if tipo == "personal":
            escrito = escrito.strip().replace(".", "")     # por si el celular le puso un punto
        espera = minutos_de_espera(clave_intentos)
        if espera:
            flash(f"Demasiados intentos desde este celular. Esperá {espera} minuto(s).", "error")
        elif fila and fila["hash"] and check_password_hash(fila["hash"], escrito):
            intentos_fallidos.pop(clave_intentos, None)
            if tipo == "personal" and turno_abierto() is None:
                flash("El turno está cerrado. Vas a poder entrar cuando lo abran.", "error")
                return redirect(url_for("entrar"))
            session.clear()
            session.permanent = True
            session["tipo"], session["id"] = tipo, id_
            flash(f"Hola, {fila['nombre']} 👋", "ok")
            return redirect(url_for("salon"))
        else:
            fallo(clave_intentos)
            flash("PIN incorrecto." if tipo == "personal" else "Contraseña incorrecta.", "error")
        return redirect(url_for("entrar", tipo=tipo, id=id_))

    elegido = None
    if tipo == "admin" and id_:
        elegido = db.execute("SELECT id, nombre FROM administradores WHERE id = ? AND activo = 1", (id_,)).fetchone()
    elif tipo == "personal" and id_:
        elegido = db.execute("SELECT id, nombre FROM empleados WHERE id = ? AND activo = 1", (id_,)).fetchone()
    admins = db.execute("SELECT id, nombre FROM administradores WHERE activo = 1 ORDER BY nombre").fetchall()
    # Primero el equipo de hoy (así cada uno se encuentra rápido), después el resto
    personal = db.execute("""
        SELECT id, nombre, puesto, pin_hash IS NOT NULL AS tiene_pin,
               id IN (SELECT empleado_id FROM equipos WHERE fecha = ?) AS hoy
        FROM empleados WHERE activo = 1
        ORDER BY hoy DESC, nombre
    """, (fecha_de_la_noche().isoformat(),)).fetchall()
    return render_template("entrar.html", admins=admins, personal=personal,
                           alerta_intentos=muchos_errores_en_la_ultima_hora(),
                           elegido=elegido, tipo=tipo, turno=turno_abierto())


@app.route("/salir", methods=["POST"])
def salir():
    session.clear()
    flash("Saliste. ¡Buena noche!", "ok")
    return redirect(url_for("entrar"))


@app.route("/primera-vez", methods=["GET", "POST"])
def primera_vez():
    """Solo aparece cuando todavía no hay ningún administrador: se crea el primero.
    Y solo desde la compu donde corre el sistema: si no, el primer celular del Wi-Fi
    que entrara se quedaría con el sistema."""
    if hay_administradores():
        return redirect(url_for("entrar"))
    if request.remote_addr not in ("127.0.0.1", "::1"):
        return render_template("error.html", titulo="Primero, desde la compu",
                               mensaje="El primer usuario se crea en la compu donde está prendido el sistema "
                                       "(entrando a http://localhost:5000). Después ya se puede entrar desde el celular."), 403
    if request.method == "POST":
        nombre = request.form.get("nombre", "").strip()
        clave, repetir = request.form.get("clave", ""), request.form.get("repetir", "")
        error = validar_clave(clave, repetir)
        if not nombre:
            error = "Escribí tu nombre."
        if error:
            flash(error, "error")
        else:
            db = obtener_db()
            cursor = db.execute("INSERT INTO administradores (nombre, clave_hash) VALUES (?, ?)",
                                (nombre, generate_password_hash(clave)))
            db.commit()
            session.clear()
            session.permanent = True
            session["tipo"], session["id"] = "admin", cursor.lastrowid
            flash(f"Listo, {nombre}. Ahora poné los PIN del personal en 👥 Personal.", "ok")
            return redirect(url_for("salon"))
    return render_template("primera_vez.html")


def validar_clave(clave, repetir):
    if len(clave) < 6:
        return "La contraseña tiene que tener al menos 6 caracteres."
    if clave != repetir:
        return "Las dos contraseñas no coinciden."
    return None


def pin_valido(pin):
    return len(pin) == 4 and pin.isdigit()


@app.route("/usuarios", methods=["GET", "POST"])
def usuarios():
    """Los que ven todo: jefe, encargado, desarrollador. (El personal tiene su PIN en Personal.)"""
    db = obtener_db()
    if request.method == "POST":
        accion = request.form.get("accion")
        admin_id = request.form.get("admin_id", type=int)
        if accion == "agregar":
            nombre = request.form.get("nombre", "").strip()
            error = validar_clave(request.form.get("clave", ""), request.form.get("repetir", ""))
            if not nombre:
                error = "Escribí el nombre."
            if error:
                flash(error, "error")
            else:
                db.execute("INSERT INTO administradores (nombre, clave_hash) VALUES (?, ?)",
                           (nombre, generate_password_hash(request.form["clave"])))
                db.commit()
                flash(f"{nombre} ya puede entrar con su contraseña.", "ok")
        elif accion == "clave":
            error = validar_clave(request.form.get("clave", ""), request.form.get("repetir", ""))
            if error:
                flash(error, "error")
            else:
                db.execute("UPDATE administradores SET clave_hash = ? WHERE id = ?",
                           (generate_password_hash(request.form["clave"]), admin_id))
                db.commit()
                flash("Contraseña cambiada.", "ok")
        elif accion == "baja":
            activos = db.execute("SELECT COUNT(*) FROM administradores WHERE activo = 1").fetchone()[0]
            if admin_id == g.usuario["id"]:
                flash("No te podés dar de baja a vos mismo.", "error")
            elif activos <= 1:
                flash("Tiene que quedar al menos un administrador.", "error")
            else:
                db.execute("UPDATE administradores SET activo = 0 WHERE id = ?", (admin_id,))
                db.commit()
                flash("Dado de baja: ya no puede entrar.", "ok")
        return redirect(url_for("usuarios"))
    admins = db.execute("SELECT id, nombre FROM administradores WHERE activo = 1 ORDER BY nombre").fetchall()
    sin_pin = db.execute("SELECT COUNT(*) FROM empleados WHERE activo = 1 AND pin_hash IS NULL").fetchone()[0]
    return render_template("usuarios.html", admins=admins, sin_pin=sin_pin)


@app.route("/")
def salon():
    db = obtener_db()
    turno = turno_abierto()

    # Todas las mesas activas, con su sector.
    mesas = db.execute("""
        SELECT mesas.id, mesas.nombre, sectores.id AS sector_id, sectores.nombre AS sector
        FROM mesas
        JOIN sectores ON mesas.sector_id = sectores.id
        WHERE mesas.activa = 1 AND sectores.activo = 1
        ORDER BY sectores.id, mesas.id
    """).fetchall()

    # Los pedidos abiertos del turno, con su total.
    # Una sola consulta para todas las mesas (y no una consulta por mesa).
    abiertos = {}
    cuentas_clientes = []
    if turno:
        filas = db.execute("""
            SELECT pedidos.id, pedidos.mesa_id, pedidos.hora, pedidos.personas,
                   clientes.nombre AS cliente,
                   COALESCE(SUM(detalle_pedido.cantidad * detalle_pedido.precio_unitario), 0)
                       - pedidos.descuento AS total,
                   COALESCE(SUM(detalle_pedido.cantidad), 0) AS unidades,
                   COALESCE(SUM(CASE WHEN detalle_pedido.enviado_en IS NULL
                                     THEN detalle_pedido.cantidad END), 0) AS sin_enviar
            FROM pedidos
            LEFT JOIN detalle_pedido ON detalle_pedido.pedido_id = pedidos.id
            LEFT JOIN clientes ON clientes.id = pedidos.cliente_id
            WHERE pedidos.turno_id = ? AND pedidos.cerrado = 0
            GROUP BY pedidos.id
        """, (turno["id"],)).fetchall()

        for fila in filas:
            datos = dict(fila)
            datos["minutos"] = minutos_desde(fila["hora"])
            if fila["mesa_id"] is not None:
                # Una mesa puede tener más de una cuenta (dos parejas que se juntaron)
                abiertos.setdefault(fila["mesa_id"], []).append(datos)
            else:
                cuentas_clientes.append(datos)   # cuentas de clientes frecuentes sin mesa

    # Mesas sumadas a otra cuenta (grupo grande): {mesa_id: nombre de la mesa principal}
    extras = {}
    if turno:
        for fila in db.execute("""
            SELECT mesas_extra.mesa_id, principal.nombre AS principal, pedidos.id AS pedido_id
            FROM mesas_extra
            JOIN pedidos ON pedidos.id = mesas_extra.pedido_id
            JOIN mesas AS principal ON principal.id = pedidos.mesa_id
            WHERE pedidos.turno_id = ? AND pedidos.cerrado = 0
        """, (turno["id"],)):
            extras[fila["mesa_id"]] = dict(fila)

    # Agrupamos las mesas por sector: {"Primera": [mesa, mesa...], "Segunda": [...]}
    sectores = {}
    for mesa in mesas:
        cuentas = abiertos.get(mesa["id"], [])
        resumen_mesa = None
        if cuentas:
            resumen_mesa = {
                "id": cuentas[0]["id"], "cuentas": len(cuentas),
                "total": sum(c["total"] for c in cuentas),
                "unidades": sum(c["unidades"] for c in cuentas),
                "sin_enviar": sum(c["sin_enviar"] for c in cuentas),
                "minutos": max(c["minutos"] for c in cuentas),
                "personas": sum(c["personas"] or 0 for c in cuentas),
                "ids": [c["id"] for c in cuentas],
                "nombres": [c["cliente"] for c in cuentas if c["cliente"]],
            }
        sectores.setdefault(mesa["sector"], []).append({
            "id": mesa["id"], "nombre": mesa["nombre"], "pedido": resumen_mesa,
            "unida_a": extras.get(mesa["id"]),
        })

    todas = [c for lista in abiertos.values() for c in lista]
    resumen = {
        "ocupadas": len(abiertos) + len(extras),
        "total_mesas": len(mesas),
        "abierto": sum(p["total"] for p in todas) + sum(c["total"] for c in cuentas_clientes),
    }

    avisos = avisos_comida_lista(turno["id"]) if turno else []
    equipo = equipo_del_turno(turno["id"]) if turno else {}
    con_aviso = {a["pedido_id"] for a in avisos}

    # Al encargado: aviso de lo que queda poco en la barra
    stock_bajo = [i for i in lista_de_stock() if i["bajo"]] if g.usuario and g.usuario["admin"] else []

    return render_template(
        "salon.html",
        stock_bajo=stock_bajo,
        turno=turno,
        avisos=avisos,
        con_aviso=con_aviso,
        equipo=equipo,
        sectores=sectores,
        cuentas_clientes=cuentas_clientes,
        resumen=resumen,
    )


# ---------------------------------------------------------------
# Abrir turno
# ---------------------------------------------------------------

@app.route("/turno/abrir", methods=["POST"])
def abrir_turno():
    if turno_abierto():
        flash("Ya hay un turno abierto.", "error")
        return redirect(url_for("salon"))

    caja = numero_del_formulario("caja_inicial")
    if caja is None or caja < 0:
        flash("La caja inicial tiene que ser un número.", "error")
        return redirect(url_for("salon"))

    noche = fecha_de_la_noche().isoformat()   # si se abre después de medianoche (ej: tras un corte), es la noche de ayer
    db = obtener_db()
    with db:   # turno + equipo: se guardan juntos
        cursor = db.execute("""
            INSERT INTO turnos (fecha, hora_inicio, caja_inicial)
            VALUES (?, strftime('%H:%M', 'now', 'localtime'), ?)
        """, (noche, caja))
        # El equipo que armaste el miércoles para hoy entra solo al turno.
        cargados = db.execute("""
            INSERT INTO turno_empleados (turno_id, empleado_id, pago)
            SELECT ?, empleados.id, empleados.pago_por_noche
            FROM equipos JOIN empleados ON empleados.id = equipos.empleado_id
            WHERE equipos.fecha = ? AND empleados.activo = 1
        """, (cursor.lastrowid, noche)).rowcount
    if cargados:
        flash(f"Turno abierto con el equipo de hoy ({cargados} personas). ¡Buena noche!", "ok")
    else:
        flash("Turno abierto. No había equipo armado para hoy: cargalo en 'Equipo de hoy'.", "error")
    return redirect(url_for("salon"))


def numero_del_formulario(campo):
    """Lee un número entero de un formulario. Devuelve None si no es un número.
    Acepta '45.000' o '45000' (el mozo puede escribir con punto de miles)."""
    texto = request.form.get(campo, "").strip().replace(".", "").replace("$", "")
    try:
        return int(texto)
    except ValueError:
        return None


# ---------------------------------------------------------------
# Pantalla 2: PEDIDO de una mesa (o de un cliente frecuente)
# ---------------------------------------------------------------

def buscar_pedido(pedido_id):
    """Trae un pedido con el nombre de su mesa o cliente. Corta con 404 si no existe."""
    pedido = obtener_db().execute("""
        SELECT pedidos.*, (CASE WHEN mesas.nombre IS NOT NULL AND clientes.nombre IS NOT NULL THEN mesas.nombre || ' · ' || clientes.nombre ELSE COALESCE(mesas.nombre, clientes.nombre) END) AS lugar,
               pedidos.cliente_id IS NOT NULL AS es_cliente
        FROM pedidos
        LEFT JOIN mesas ON mesas.id = pedidos.mesa_id
        LEFT JOIN clientes ON clientes.id = pedidos.cliente_id
        WHERE pedidos.id = ?
    """, (pedido_id,)).fetchone()
    if pedido is None:
        abort(404)
    return pedido


def items_y_total(pedido_id):
    """Los productos de un pedido y su subtotal (sin descuento)."""
    items = obtener_db().execute(f"""
        SELECT detalle_pedido.id, productos.nombre, detalle_pedido.cantidad,
               detalle_pedido.precio_unitario,
               detalle_pedido.cantidad * detalle_pedido.precio_unitario AS subtotal,
               detalle_pedido.listo_en, categorias.va_a_cocina, detalle_pedido.nota,
               {DESTINO} AS destino,
               detalle_pedido.enviado_en
        FROM detalle_pedido
        JOIN productos ON productos.id = detalle_pedido.producto_id
        JOIN categorias ON categorias.id = productos.categoria_id
        WHERE detalle_pedido.pedido_id = ?
        ORDER BY detalle_pedido.id
    """, (pedido_id,)).fetchall()
    return items, sum(item["subtotal"] for item in items)


def carta_por_categoria():
    """{"Cervezas": [producto, producto...], "Pizzas": [...]} solo con productos activos."""
    productos = obtener_db().execute("""
        SELECT productos.id, productos.nombre, CAST(productos.precio AS INTEGER) AS precio,
               categorias.nombre AS categoria, productos.subcategoria
        FROM productos
        JOIN categorias ON categorias.id = productos.categoria_id
        WHERE productos.activo = 1
        ORDER BY categorias.id, productos.nombre
    """).fetchall()
    carta = {}
    for producto in productos:
        carta.setdefault(producto["categoria"], []).append(producto)
    return carta


def agrupar_por_subcategoria(productos):
    """[(grupo, [productos])]. Tragos en el orden de SUBCATEGORIAS_TRAGOS y vinos
    en el orden de la carta (ORDEN_VINOS). "Otros" siempre al final."""
    grupos = {}
    for p_ in productos:
        grupos.setdefault(p_["subcategoria"] or "Otros", []).append(p_)

    def posicion(grupo):
        if grupo == "Otros":
            return (2, 0, "")
        if grupo in SUBCATEGORIAS_TRAGOS:
            return (0, list(SUBCATEGORIAS_TRAGOS).index(grupo), "")
        if grupo in ORDEN_VINOS:
            return (0, ORDEN_VINOS.index(grupo), "")
        return (1, 0, grupo)       # un vino nuevo que no está en la carta: antes de "Otros"
    return sorted(grupos.items(), key=lambda par: posicion(par[0]))


app.jinja_env.globals["agrupar_por_subcategoria"] = agrupar_por_subcategoria


@app.route("/mesa/<int:mesa_id>")
def ver_mesa(mesa_id):
    """Si la mesa tiene una cuenta abierta, vamos a esa cuenta.
    Si está libre, mostramos la carta para empezar una cuenta nueva."""
    turno = turno_abierto()
    if not turno:
        flash("Primero hay que abrir el turno.", "error")
        return redirect(url_for("salon"))

    db = obtener_db()
    mesa = db.execute("SELECT * FROM mesas WHERE id = ?", (mesa_id,)).fetchone()
    if mesa is None:
        abort(404)

    cuentas = db.execute("""
        SELECT pedidos.id, pedidos.hora,
               (SELECT nombre FROM clientes WHERE id = pedidos.cliente_id) AS nombre,
               COALESCE((SELECT SUM(cantidad * precio_unitario) FROM detalle_pedido
                         WHERE pedido_id = pedidos.id), 0) - pedidos.descuento AS total,
               (SELECT anterior.nombre FROM cambios_mesa
                JOIN mesas AS anterior ON anterior.id = cambios_mesa.mesa_anterior_id
                WHERE cambios_mesa.pedido_id = pedidos.id AND cambios_mesa.mesa_nueva_id = ?
                ORDER BY cambios_mesa.id DESC LIMIT 1) AS venia_de
        FROM pedidos WHERE mesa_id = ? AND turno_id = ? AND cerrado = 0 ORDER BY pedidos.id
    """, (mesa_id, mesa_id, turno["id"])).fetchall()
    if len(cuentas) == 1:
        return redirect(url_for("ver_pedido", pedido_id=cuentas[0]["id"]))
    if len(cuentas) > 1:
        # Dos parejas que se juntaron: cada una con su cuenta. Elegís cuál abrir.
        return render_template("elegir_cuenta.html", mesa=mesa, cuentas=cuentas)

    # ¿Está sumada a la cuenta de otra mesa (grupo grande)? Entonces vamos a esa cuenta.
    sumada = db.execute("""
        SELECT pedidos.id FROM mesas_extra JOIN pedidos ON pedidos.id = mesas_extra.pedido_id
        WHERE mesas_extra.mesa_id = ? AND pedidos.turno_id = ? AND pedidos.cerrado = 0
    """, (mesa_id, turno["id"])).fetchone()
    if sumada:
        return redirect(url_for("ver_pedido", pedido_id=sumada["id"]))

    return render_template("pedido.html", pedido=None, lugar=mesa["nombre"],
                           mesa_id=mesa_id, items=[], total=0,
                           carta=carta_por_categoria())


@app.route("/pedido/<int:pedido_id>")
def ver_pedido(pedido_id):
    pedido = buscar_pedido(pedido_id)
    # Entrar a la mesa = "ya vi que la comida está lista". Nadie toca "Entregado".
    db = obtener_db()
    db.execute("""
        UPDATE detalle_pedido SET aviso_visto = 1
        WHERE pedido_id = ? AND listo_en IS NOT NULL AND aviso_visto = 0
    """, (pedido_id,))
    db.commit()
    items, subtotal = items_y_total(pedido_id)
    return render_template("pedido.html", pedido=pedido, lugar=pedido["lugar"],
                           mesa_id=pedido["mesa_id"], items=items,
                           total=subtotal - pedido["descuento"],
                           carta=carta_por_categoria(), cambios=historial_mesas(pedido_id),
                           sumadas=mesas_sumadas(pedido_id))


@app.route("/mesa/<int:mesa_id>/agregar", methods=["POST"])
def agregar_a_mesa(mesa_id):
    """Primer producto de una mesa libre: crea la cuenta y agrega el producto."""
    turno = turno_abierto()
    if not turno:
        return redirect(url_for("salon"))
    if mesa_id in mesas_ocupadas(turno["id"]):
        # Alguien la ocupó mientras tanto (o está sumada a otra cuenta): vamos a verla.
        return redirect(url_for("ver_mesa", mesa_id=mesa_id))
    db = obtener_db()
    personas = request.form.get("personas", type=int)
    personas = max(1, min(personas, 99)) if personas else None
    cursor = db.execute(
        "INSERT INTO pedidos (turno_id, mesa_id, personas) VALUES (?, ?, ?)",
        (turno["id"], mesa_id, personas)
    )
    pedido_id = cursor.lastrowid      # el id que SQLite le acaba de dar al pedido
    sumar_producto(pedido_id, int(request.form["producto_id"]), cantidad_del_formulario(),
                   nota_del_formulario())
    db.commit()
    return redirect(url_for("ver_pedido", pedido_id=pedido_id))


@app.route("/pedido/<int:pedido_id>/agregar", methods=["POST"])
def agregar_a_pedido(pedido_id):
    pedido = buscar_pedido(pedido_id)
    if pedido["cerrado"]:
        flash("Esa cuenta ya está cerrada.", "error")
        return redirect(url_for("salon"))
    sumar_producto(pedido_id, int(request.form["producto_id"]), cantidad_del_formulario(),
                   nota_del_formulario())
    obtener_db().commit()
    return redirect(url_for("ver_pedido", pedido_id=pedido_id))


def cantidad_del_formulario():
    """Cuántas unidades agregar (el [ − ] 1 [ + ] de arriba de la carta). Entre 1 y 50."""
    cantidad = request.form.get("cantidad", type=int) or 1
    return max(1, min(cantidad, 50))


def nota_del_formulario():
    """La opción elegida y/o la nota libre ("Pepino", "Al plato · poco hielo"). Vacía = None."""
    nota = " ".join(request.form.get("nota", "").split())[:120]
    return nota or None


# ¿Quién prepara cada cosa?
#   cocina -> la comida (categorías con va_a_cocina = 1)
#   barra  -> SOLO los tragos: el bartender no se encarga de cervezas, vinos ni gaseosas
#   mozo   -> lo demás (cervezas, vinos, gaseosas...): sin comanda, el mozo lo sirve
#             (igual se descuenta del stock al enviar)
#   (y los jugos que se hacen en la barra, aunque en la carta estén en Gaseosas)
CATEGORIAS_DE_BARRA = ["Tragos"]
# Qué prepara la barra se guarda en cada producto (columna productos.va_a_barra), marcado la
# primera vez para los Tragos y los jugos de la casa. Después manda la marca: si se le cambia el nombre a "Limonada", sigue yendo a la barra.
# Los productos nuevos de la carta se marcan al agregarlos (🍽️ Carta).
DESTINO = ("(CASE WHEN categorias.va_a_cocina = 1 THEN 'cocina' "
           "WHEN productos.va_a_barra = 1 THEN 'barra' ELSE 'mozo' END)")


def sumar_producto(pedido_id, producto_id, cantidad=1, nota=None):
    """Si el producto ya está en la cuenta, suma la cantidad. Si no, lo agrega.
    Guardamos el precio DE HOY en precio_unitario (la "foto" del precio)."""
    db = obtener_db()
    producto = db.execute("""
        SELECT productos.precio, categorias.va_a_cocina
        FROM productos JOIN categorias ON categorias.id = productos.categoria_id
        WHERE productos.id = ? AND productos.activo = 1
    """, (producto_id,)).fetchone()
    if producto is None:
        abort(400)
    precio = int(producto["precio"])

    # Solo sumamos sobre un renglón que TODAVÍA NO SE ENVIÓ (el borrador del mozo).
    # Si la comanda ya se mandó y la mesa pide otro fernet, es un renglón nuevo
    # que va a salir en la próxima comanda, al final de la cola.
    # Mismo producto con otra nota (gin con pepino / con pomelo) = otro renglón.
    existente = db.execute("""
        SELECT id FROM detalle_pedido
        WHERE pedido_id = ? AND producto_id = ? AND precio_unitario = ?
          AND COALESCE(nota, '') = COALESCE(?, '') AND enviado_en IS NULL
    """, (pedido_id, producto_id, precio, nota)).fetchone()

    if existente:
        db.execute("UPDATE detalle_pedido SET cantidad = cantidad + ? WHERE id = ?",
                   (cantidad, existente["id"]))
    else:
        # Queda como BORRADOR (enviado_en vacío): no le llega a nadie hasta que el mozo
        # toca "Enviar comanda". Ahí la comida va a la cocina y la bebida a la barra.
        db.execute("""
            INSERT INTO detalle_pedido (pedido_id, producto_id, cantidad, precio_unitario, pedido_en, nota,
                                        cargado_por)
            VALUES (?, ?, ?, ?, datetime('now', 'localtime'), ?, ?)
        """, (pedido_id, producto_id, cantidad, precio, nota, g.usuario["nombre"] if g.get("usuario") else None))
    reajustar_descuento(pedido_id)


def reajustar_descuento(pedido_id):
    """Si cambian los productos de una cuenta con descuento:
    - "Empleado" (50%) se vuelve a calcular sobre el total nuevo;
    - un descuento en plata nunca puede ser mayor que el total (si no, la cuenta quedaba en negativo)."""
    db = obtener_db()
    pedido = db.execute("SELECT descuento, descuento_pct FROM pedidos WHERE id = ?", (pedido_id,)).fetchone()
    if not pedido or not (pedido["descuento"] or pedido["descuento_pct"]):
        return
    subtotal = db.execute("SELECT COALESCE(SUM(cantidad * precio_unitario), 0) FROM detalle_pedido WHERE pedido_id = ?",
                          (pedido_id,)).fetchone()[0]
    nuevo = subtotal * pedido["descuento_pct"] // 100 if pedido["descuento_pct"] else min(pedido["descuento"], subtotal)
    if nuevo != pedido["descuento"]:
        db.execute("UPDATE pedidos SET descuento = ? WHERE id = ?", (nuevo, pedido_id))
        if not pedido["descuento_pct"]:
            flash(f"⚠️ El descuento se ajustó a {formato_plata(nuevo)} porque cambió el total.", "error")


def cliente_por_nombre(nombre):
    """Busca el cliente por nombre (sin importar mayúsculas) o lo crea. Devuelve su id."""
    db = obtener_db()
    fila = db.execute("SELECT id FROM clientes WHERE lower(nombre) = lower(?)", (nombre,)).fetchone()
    if fila:
        return fila["id"]
    return db.execute("INSERT INTO clientes (nombre) VALUES (?)", (nombre,)).lastrowid


def nombres_de_clientes():
    return [f["nombre"] for f in obtener_db().execute(
        "SELECT nombre FROM clientes WHERE activo = 1 ORDER BY nombre")]


@app.route("/cliente/nueva", methods=["GET", "POST"])
def abrir_cuenta_cliente():
    """Cuenta a nombre de un cliente fijo, sin mesa (ej: Miguel, Adrián y Luis en la barra,
    cada uno con la suya). Si el nombre es nuevo, queda guardado para la próxima."""
    turno = turno_abierto()
    if not turno:
        flash("Primero hay que abrir el turno.", "error")
        return redirect(url_for("salon"))
    db = obtener_db()

    if request.method == "POST":
        nombre = request.form.get("nombre", "").strip()
        if not nombre:
            flash("Escribí el nombre del cliente.", "error")
            return redirect(url_for("abrir_cuenta_cliente"))
        with db:
            cliente_id = cliente_por_nombre(nombre)
            # Si ya tiene una cuenta abierta esta noche, vamos a esa (no se duplica).
            abierta = db.execute("""
                SELECT id FROM pedidos WHERE turno_id = ? AND cliente_id = ? AND cerrado = 0
            """, (turno["id"], cliente_id)).fetchone()
            if abierta:
                pedido_id = abierta["id"]
            else:
                pedido_id = db.execute("""
                    INSERT INTO pedidos (turno_id, cliente_id, personas) VALUES (?, ?, 1)
                """, (turno["id"], cliente_id)).lastrowid
        if abierta:
            flash(f"{nombre} ya tenía una cuenta abierta: es esta.", "ok")
        return redirect(url_for("ver_pedido", pedido_id=pedido_id))

    return render_template("nombre_cuenta.html", titulo="👤 Abrir cuenta a nombre",
                           volver=url_for("salon"), nombre="",
                           clientes=nombres_de_clientes(), boton="Abrir cuenta")


@app.route("/pedido/<int:pedido_id>/nombre", methods=["GET", "POST"])
def nombre_de_cuenta(pedido_id):
    """Corregir el nombre de una cuenta de cliente (ej: se escribió mal)."""
    pedido = buscar_pedido(pedido_id)
    if pedido["cerrado"]:
        return redirect(url_for("salon"))
    db = obtener_db()
    if request.method == "POST":
        nombre = request.form.get("nombre", "").strip()
        if not nombre:
            flash("La cuenta necesita un nombre.", "error")
        else:
            with db:
                db.execute("UPDATE pedidos SET cliente_id = ? WHERE id = ?",
                           (cliente_por_nombre(nombre) if nombre else None, pedido_id))
        return redirect(url_for("ver_pedido", pedido_id=pedido_id))

    actual = db.execute("SELECT nombre FROM clientes WHERE id = ?", (pedido["cliente_id"],)).fetchone() \
        if pedido["cliente_id"] else None
    return render_template("nombre_cuenta.html", titulo=f'🏷️ Cambiar nombre · {pedido["lugar"]}',
                           volver=url_for("ver_pedido", pedido_id=pedido_id),
                           nombre=actual["nombre"] if actual else "",
                           clientes=nombres_de_clientes(), boton="Guardar")


@app.route("/pedido/<int:pedido_id>/personas", methods=["POST"])
def cambiar_personas(pedido_id):
    """Se sumó o se fue alguien de la mesa: [−] 👥 4 [+] en la cuenta."""
    pedido = buscar_pedido(pedido_id)
    if not pedido["cerrado"]:
        personas = (pedido["personas"] or 0) + (1 if request.form.get("cambio") == "mas" else -1)
        obtener_db().execute("UPDATE pedidos SET personas = ? WHERE id = ?",
                             (max(1, min(personas, 99)), pedido_id))
        obtener_db().commit()
    return redirect(url_for("ver_pedido", pedido_id=pedido_id))


@app.route("/pedido/<int:pedido_id>/otro/<int:detalle_id>", methods=["POST"])
def otro_igual(pedido_id, detalle_id):
    """El [+] de la cuenta: uno más del mismo producto (al precio de hoy)."""
    pedido = buscar_pedido(pedido_id)
    if pedido["cerrado"]:
        return redirect(url_for("salon"))
    fila = obtener_db().execute(
        "SELECT producto_id, nota FROM detalle_pedido WHERE id = ? AND pedido_id = ?",
        (detalle_id, pedido_id)).fetchone()
    if fila:
        sumar_producto(pedido_id, fila["producto_id"], 1, fila["nota"])
        obtener_db().commit()
    return redirect(url_for("ver_pedido", pedido_id=pedido_id))


@app.route("/pedido/<int:pedido_id>/enviar", methods=["POST"])
def enviar_comanda(pedido_id):
    """📤 Manda lo que el mozo cargó: todo sale con LA MISMA HORA de envío,
    así entra a la cola de la cocina y de la barra en el lugar que le toca."""
    pedido = buscar_pedido(pedido_id)
    if pedido["cerrado"]:
        return redirect(url_for("salon"))
    db = obtener_db()
    conteo = db.execute(f"""
        SELECT COALESCE(SUM(CASE WHEN {DESTINO} = 'cocina' THEN cantidad END), 0) AS cocina,
               COALESCE(SUM(CASE WHEN {DESTINO} = 'barra' THEN cantidad END), 0) AS barra,
               COALESCE(SUM(CASE WHEN {DESTINO} = 'mozo' THEN cantidad END), 0) AS mozo
        FROM detalle_pedido
        JOIN productos ON productos.id = detalle_pedido.producto_id
        JOIN categorias ON categorias.id = productos.categoria_id
        WHERE detalle_pedido.pedido_id = ? AND detalle_pedido.enviado_en IS NULL
    """, (pedido_id,)).fetchone()
    if not (conteo["cocina"] or conteo["barra"] or conteo["mozo"]):
        flash("No hay nada nuevo para enviar.", "error")
        return redirect(url_for("ver_pedido", pedido_id=pedido_id))
    # Lo que sirve el mozo (cervezas, vinos, gaseosas) no genera comanda: queda "listo" ya
    db.execute(f"""
        UPDATE detalle_pedido SET listo_en = datetime('now', 'localtime'), aviso_visto = 1
        WHERE pedido_id = ? AND enviado_en IS NULL
          AND producto_id IN (SELECT productos.id FROM productos
                              JOIN categorias ON categorias.id = productos.categoria_id
                              WHERE {DESTINO} = 'mozo')
    """, (pedido_id,))
    db.execute("""
        UPDATE detalle_pedido SET enviado_en = datetime('now', 'localtime')
        WHERE pedido_id = ? AND enviado_en IS NULL
    """, (pedido_id,))
    db.commit()
    partes = []
    if conteo["barra"]:
        partes.append(f'{conteo["barra"]} a la barra')
    if conteo["cocina"]:
        partes.append(f'{conteo["cocina"]} a la cocina')
    if conteo["mozo"]:
        partes.append(f'{conteo["mozo"]} para servir vos')
    flash(f"📤 Comanda enviada ({pedido['lugar']}): " + " y ".join(partes) + ".", "ok")
    return redirect(url_for("salon"))


@app.route("/pedido/<int:pedido_id>/nota/<int:detalle_id>", methods=["POST"])
def poner_nota(pedido_id, detalle_id):
    """El 📝 de la cuenta: nota libre en un renglón ("poco hielo", "sin aceitunas").
    Si ese renglón ya salió de la cocina, la nota queda solo como registro."""
    pedido = buscar_pedido(pedido_id)
    if not pedido["cerrado"]:
        db = obtener_db()
        db.execute("UPDATE detalle_pedido SET nota = ? WHERE id = ? AND pedido_id = ?",
                   (nota_del_formulario(), detalle_id, pedido_id))
        db.commit()
    return redirect(url_for("ver_pedido", pedido_id=pedido_id))


@app.route("/pedido/<int:pedido_id>/quitar/<int:detalle_id>", methods=["POST"])
def quitar_de_pedido(pedido_id, detalle_id):
    """Resta 1 unidad. Si llega a 0, borra el renglón."""
    pedido = buscar_pedido(pedido_id)
    if pedido["cerrado"]:
        return redirect(url_for("salon"))
    db = obtener_db()
    # El personal solo puede sacar lo que todavía no mandó. Lo ya enviado a la cocina o
    # a la barra lo saca el encargado (así nadie "borra" algo que ya se sirvió).
    if not g.usuario["admin"]:
        enviado = db.execute("SELECT enviado_en FROM detalle_pedido WHERE id = ? AND pedido_id = ?",
                             (detalle_id, pedido_id)).fetchone()
        if enviado and enviado["enviado_en"]:
            flash("🔒 Eso ya se mandó. Para sacarlo, pedíselo al encargado.", "error")
            return redirect(url_for("ver_pedido", pedido_id=pedido_id))
    db.execute("""
        UPDATE detalle_pedido SET cantidad = cantidad - 1
        WHERE id = ? AND pedido_id = ?
    """, (detalle_id, pedido_id))
    db.execute("DELETE FROM detalle_pedido WHERE id = ? AND cantidad <= 0", (detalle_id,))
    reajustar_descuento(pedido_id)
    db.commit()
    return redirect(url_for("ver_pedido", pedido_id=pedido_id))


# ---------------------------------------------------------------
# CAMBIAR DE MESA
# ---------------------------------------------------------------

def mesas_ocupadas(turno_id):
    """Mesas con una cuenta abierta: como mesa principal o sumadas a una cuenta."""
    filas = obtener_db().execute("""
        SELECT mesa_id FROM pedidos
        WHERE turno_id = ? AND cerrado = 0 AND mesa_id IS NOT NULL
        UNION
        SELECT mesas_extra.mesa_id FROM mesas_extra
        JOIN pedidos ON pedidos.id = mesas_extra.pedido_id
        WHERE pedidos.turno_id = ? AND pedidos.cerrado = 0
    """, (turno_id, turno_id)).fetchall()
    return {f["mesa_id"] for f in filas}


def mesas_por_sector(excluir_pedido=None):
    """Todas las mesas activas, marcando cuáles están libres y cuáles tienen cuenta."""
    db = obtener_db()
    turno = turno_abierto()
    ocupadas = mesas_ocupadas(turno["id"])
    principales = {f["mesa_id"] for f in db.execute(
        "SELECT mesa_id FROM pedidos WHERE turno_id = ? AND cerrado = 0 AND id != ?",
        (turno["id"], excluir_pedido or -1))}
    sectores = {}
    for mesa in db.execute("""
        SELECT mesas.id, mesas.nombre, sectores.nombre AS sector
        FROM mesas JOIN sectores ON sectores.id = mesas.sector_id
        WHERE mesas.activa = 1 AND sectores.activo = 1 ORDER BY sectores.id, mesas.id
    """):
        sectores.setdefault(mesa["sector"], []).append({
            **dict(mesa), "libre": mesa["id"] not in ocupadas,
            "con_cuenta": mesa["id"] in principales,    # se puede compartir (cuentas separadas)
        })
    return sectores


@app.route("/pedido/<int:pedido_id>/mover", methods=["GET", "POST"])
def mover_pedido(pedido_id):
    """Pasa la cuenta a otra mesa:
    - a una mesa LIBRE (de la 38 al Sillón), o
    - a una mesa CON OTRA CUENTA (dos parejas que se juntan): misma mesa, cuentas separadas.
    La mesa vieja queda libre y el cambio queda registrado."""
    pedido = buscar_pedido(pedido_id)
    turno = turno_abierto()
    if pedido["cerrado"] or not turno:
        flash("Esa cuenta ya está cerrada.", "error")
        return redirect(url_for("salon"))
    db = obtener_db()
    sectores = mesas_por_sector(excluir_pedido=pedido_id)
    mesas = {m_["id"]: m_ for lista in sectores.values() for m_ in lista}

    if request.method == "POST":
        nueva = request.form.get("mesa_id", type=int)
        destino = mesas.get(nueva)
        if destino is None or nueva == pedido["mesa_id"] or not (destino["libre"] or destino["con_cuenta"]):
            flash("No se puede pasar a esa mesa.", "error")
            return redirect(url_for("mover_pedido", pedido_id=pedido_id))
        with db:
            db.execute("""
                INSERT INTO cambios_mesa (pedido_id, mesa_anterior_id, mesa_nueva_id, hora)
                VALUES (?, ?, ?, datetime('now', 'localtime'))
            """, (pedido_id, pedido["mesa_id"], nueva))
            db.execute("UPDATE pedidos SET mesa_id = ? WHERE id = ?", (nueva, pedido_id))
            # Si tenía mesas sumadas, quedan libres: el grupo se cambió de lugar.
            db.execute("DELETE FROM mesas_extra WHERE pedido_id = ?", (pedido_id,))
        if destino["con_cuenta"]:
            flash(f'Cuenta pasada a {destino["nombre"]}: ahora tiene 2 cuentas separadas.', "ok")
        else:
            flash(f'Cuenta pasada de {pedido["lugar"]} a {destino["nombre"]}.', "ok")
        return redirect(url_for("ver_pedido", pedido_id=pedido_id))

    return render_template("mover.html", pedido=pedido, sectores=sectores, modo="mover")


@app.route("/pedido/<int:pedido_id>/sumar-mesa", methods=["GET", "POST"])
def sumar_mesa(pedido_id):
    """Grupo grande: la cuenta ocupa también otra mesa libre (una sola cuenta)."""
    pedido = buscar_pedido(pedido_id)
    turno = turno_abierto()
    if pedido["cerrado"] or not turno or pedido["mesa_id"] is None:
        return redirect(url_for("salon"))
    sectores = mesas_por_sector(excluir_pedido=pedido_id)
    libres = {m_["id"]: m_ for lista in sectores.values() for m_ in lista if m_["libre"]}

    if request.method == "POST":
        nueva = request.form.get("mesa_id", type=int)
        if nueva not in libres:
            flash("Esa mesa no está libre.", "error")
            return redirect(url_for("sumar_mesa", pedido_id=pedido_id))
        db = obtener_db()
        db.execute("INSERT OR IGNORE INTO mesas_extra (pedido_id, mesa_id) VALUES (?, ?)",
                   (pedido_id, nueva))
        db.commit()
        flash(f'{libres[nueva]["nombre"]} sumada a la cuenta de {pedido["lugar"]}.', "ok")
        return redirect(url_for("ver_pedido", pedido_id=pedido_id))

    return render_template("mover.html", pedido=pedido, sectores=sectores, modo="sumar")


@app.route("/pedido/<int:pedido_id>/soltar-mesa/<int:mesa_id>", methods=["POST"])
def soltar_mesa(pedido_id, mesa_id):
    db = obtener_db()
    db.execute("DELETE FROM mesas_extra WHERE pedido_id = ? AND mesa_id = ?", (pedido_id, mesa_id))
    db.commit()
    return redirect(url_for("ver_pedido", pedido_id=pedido_id))


def mesas_sumadas(pedido_id):
    return obtener_db().execute("""
        SELECT mesas.id, mesas.nombre FROM mesas_extra JOIN mesas ON mesas.id = mesas_extra.mesa_id
        WHERE mesas_extra.pedido_id = ? ORDER BY mesas_extra.id
    """, (pedido_id,)).fetchall()


def historial_mesas(pedido_id):
    return obtener_db().execute("""
        SELECT anterior.nombre AS desde, nueva.nombre AS hasta, cambios_mesa.hora
        FROM cambios_mesa
        LEFT JOIN mesas AS anterior ON anterior.id = cambios_mesa.mesa_anterior_id
        JOIN mesas AS nueva ON nueva.id = cambios_mesa.mesa_nueva_id
        WHERE cambios_mesa.pedido_id = ? ORDER BY cambios_mesa.id
    """, (pedido_id,)).fetchall()


# ---------------------------------------------------------------
# Pantalla 3: COBRAR
# ---------------------------------------------------------------

def cuenta_editable(pedido):
    """Una cuenta se puede modificar solo si está abierta y es del turno abierto.
    Así nadie puede cambiar una cuenta cobrada ni un cierre de otra noche."""
    turno = turno_abierto()
    return not pedido["cerrado"] and turno is not None and pedido["turno_id"] == turno["id"]


def si_no_es_editable(pedido):
    """Si la cuenta ya está cerrada, avisa y devuelve a dónde volver. Si se puede editar, None."""
    if cuenta_editable(pedido):
        return None
    flash("Esa cuenta ya está cerrada: no se puede modificar.", "error")
    return redirect(url_for("cobrar", pedido_id=pedido["id"]))


@app.route("/pedido/<int:pedido_id>/cobrar")
def cobrar(pedido_id):
    db = obtener_db()
    pedido = buscar_pedido(pedido_id)
    items, subtotal = items_y_total(pedido_id)
    total = subtotal - pedido["descuento"]

    pagos = db.execute("""
        SELECT pagos.id, formas_pago.nombre AS forma, pagos.monto, pagos.recargo,
               (SELECT COALESCE(SUM(monto), 0) FROM propinas WHERE pago_id = pagos.id) AS propina
        FROM pagos JOIN formas_pago ON formas_pago.id = pagos.forma_pago_id
        WHERE pagos.pedido_id = ?
        ORDER BY pagos.id
    """, (pedido_id,)).fetchall()
    pagado = sum(p["monto"] for p in pagos)

    formas = db.execute("SELECT * FROM formas_pago ORDER BY id").fetchall()
    sin_enviar = db.execute("SELECT COALESCE(SUM(cantidad), 0) FROM detalle_pedido WHERE pedido_id = ? AND enviado_en IS NULL",
                            (pedido_id,)).fetchone()[0]
    return render_template("cobrar.html", pedido=pedido, items=items, subtotal=subtotal, sin_enviar=sin_enviar,
                           total=total, pagos=pagos, pagado=pagado,
                           falta=total - pagado, formas=formas, editable=cuenta_editable(pedido))


@app.route("/pedido/<int:pedido_id>/descuento", methods=["POST"])
def aplicar_descuento(pedido_id):
    pedido = buscar_pedido(pedido_id)
    if (volver := si_no_es_editable(pedido)):
        return volver
    _, subtotal = items_y_total(pedido_id)
    motivo = request.form.get("motivo", "").strip()

    porcentaje = None
    if motivo == "Empleado":
        porcentaje = 50                  # regla del bar: el personal paga la mitad
        monto = subtotal * porcentaje // 100
    else:
        monto = numero_del_formulario("monto")

    if monto is None or monto < 0 or monto > subtotal:
        flash("El descuento tiene que ser un número entre 0 y el total.", "error")
    elif monto > 0 and not motivo:
        flash("Todo descuento necesita un motivo.", "error")
    else:
        db = obtener_db()
        db.execute("UPDATE pedidos SET descuento = ?, motivo_descuento = ?, descuento_pct = ? WHERE id = ?",
                   (monto, motivo or None, porcentaje if monto else None, pedido["id"]))
        db.commit()
        flash("Descuento aplicado." if monto else "Descuento quitado.", "ok")
    return redirect(url_for("cobrar", pedido_id=pedido_id))


@app.route("/pedido/<int:pedido_id>/pago", methods=["POST"])
def registrar_pago(pedido_id):
    """Un pago parcial o total. Una mesa puede pagar en varias partes y formas."""
    pedido = buscar_pedido(pedido_id)
    if (volver := si_no_es_editable(pedido)):
        return volver
    monto = numero_del_formulario("monto")
    forma_id = request.form.get("forma_pago_id", type=int)

    db = obtener_db()
    forma = db.execute("SELECT * FROM formas_pago WHERE id = ?", (forma_id,)).fetchone()

    # 4. Doble toque: si llega el MISMO pago (misma cuenta, forma y monto) dentro de
    # 10 segundos, es el mismo toque repetido (celular lento) y no se carga dos veces.
    repetido = db.execute("""
        SELECT id FROM pagos
        WHERE pedido_id = ? AND forma_pago_id = ? AND monto = ?
          AND hora >= datetime('now', 'localtime', '-10 seconds')
    """, (pedido_id, forma_id, monto)).fetchone() if monto else None

    if repetido:
        flash("Ese pago ya estaba cargado (se tocó dos veces): no se repitió.", "error")
    elif monto is None or monto <= 0 or forma is None:
        flash("Elegí la forma de pago y un monto mayor a 0.", "error")
    else:
        # El recargo se calcula sobre lo que se paga con ESA forma (ej: crédito 10%).
        # `monto` es lo que cubre de la cuenta; `recargo` va aparte.
        propina = calcular_propina_del_cobro(monto)
        if propina is None:
            flash("El total que pidió el cliente es menor que lo que cubre de la cuenta.", "error")
            return redirect(url_for("cobrar", pedido_id=pedido_id))
        # El recargo (crédito 10%) va sobre TODO lo que pasa por el posnet, propina incluida:
        # la tarjeta cobra comisión sobre el total, así no la paga el bar ni el equipo.
        # Ej: cuenta $100, "cobrame $120" con crédito -> recargo $12 -> posnet $132, propina $20.
        recargo = round((monto + propina) * forma["recargo_pct"] / 100)

        turno_id = buscar_pedido(pedido_id)["turno_id"]
        with db:   # pago + su propina, juntos
            cursor = db.execute("""
                INSERT INTO pagos (pedido_id, forma_pago_id, monto, recargo, hora)
                VALUES (?, ?, ?, ?, datetime('now', 'localtime'))
            """, (pedido_id, forma["id"], monto, recargo))
            if propina:
                # La propina va con la misma forma del pago: efectivo (al frasco) o virtual.
                db.execute("""
                    INSERT INTO propinas (turno_id, forma_pago_id, monto, pago_id) VALUES (?, ?, ?, ?)
                """, (turno_id, forma["id"], propina, cursor.lastrowid))

        partes = [formato_plata(monto)]
        if recargo:
            partes.append(f"{forma['recargo_pct']}% de recargo")
        if propina:
            partes.append(f"{formato_plata(propina)} de propina")
        if recargo or propina:
            if forma["es_efectivo"]:
                flash(f"Cobrá {formato_plata(monto + recargo + propina)} en total ({' + '.join(partes)}).", "ok")
            else:
                flash(f"Pasá {formato_plata(monto + recargo + propina)} por el posnet ({' + '.join(partes)}).", "ok")
    return redirect(url_for("cobrar", pedido_id=pedido_id))


def calcular_propina_del_cobro(monto):
    """La propina que pidió el cliente al pagar:
    - "diez":  agregá el 10%             -> 10% de lo que cubre
    - "total": cobrame $7.000 en total   -> 7.000 - lo que cubre
    (No hay "monto libre": así nadie puede inventar una propina que no se cobró.)
    Devuelve None si el total pedido es menor que lo que cubre."""
    tipo = request.form.get("propina_tipo", "ninguna")
    valor = numero_del_formulario("propina_valor") or 0
    if tipo == "diez":
        return round(monto * 0.10)
    if tipo == "total":
        return valor - monto if valor >= monto else None
    return 0


@app.route("/pedido/<int:pedido_id>/pago/<int:pago_id>/borrar", methods=["POST"])
def borrar_pago(pedido_id, pago_id):
    if (volver := si_no_es_editable(buscar_pedido(pedido_id))):
        return volver
    db = obtener_db()
    with db:   # si el pago tenía propina, se borra con él
        db.execute("DELETE FROM propinas WHERE pago_id = ?", (pago_id,))
        db.execute("DELETE FROM pagos WHERE id = ? AND pedido_id = ?", (pago_id, pedido_id))
    return redirect(url_for("cobrar", pedido_id=pedido_id))


@app.route("/pedido/<int:pedido_id>/anular", methods=["POST"])
def anular_cuenta(pedido_id):
    """Una cuenta abierta por error (ej: "Migel" en vez de "Miguel") o que quedó vacía.
    Solo se puede si NO tiene productos NI pagos: así no se borra nada que importe."""
    pedido = buscar_pedido(pedido_id)
    if (volver := si_no_es_editable(pedido)):
        return volver
    db = obtener_db()
    tiene_algo = db.execute("""
        SELECT (SELECT COUNT(*) FROM detalle_pedido WHERE pedido_id = ?)
             + (SELECT COUNT(*) FROM pagos WHERE pedido_id = ?)
    """, (pedido_id, pedido_id)).fetchone()[0]
    if tiene_algo:
        flash("Solo se puede anular una cuenta sin productos ni pagos.", "error")
        return redirect(url_for("ver_pedido", pedido_id=pedido_id))
    with db:
        db.execute("DELETE FROM mesas_extra WHERE pedido_id = ?", (pedido_id,))
        db.execute("DELETE FROM cambios_mesa WHERE pedido_id = ?", (pedido_id,))
        db.execute("DELETE FROM pedidos WHERE id = ?", (pedido_id,))
    flash(f'Cuenta de {pedido["lugar"]} anulada.', "ok")
    return redirect(url_for("salon"))


@app.route("/pedido/<int:pedido_id>/cerrar", methods=["POST"])
def cerrar_pedido(pedido_id):
    """Cierra la cuenta y libera la mesa. Si se paga distinto al total, queda registrado
    igual (como la noche del Sillón) y el cierre de caja lo va a mostrar."""
    if (volver := si_no_es_editable(buscar_pedido(pedido_id))):
        return volver
    db = obtener_db()
    # Lo que quedó sin enviar se cobró igual: se da por servido (así también se descuenta del stock)
    db.execute("""
        UPDATE detalle_pedido SET enviado_en = datetime('now', 'localtime'),
                                  listo_en = COALESCE(listo_en, datetime('now', 'localtime')), aviso_visto = 1
        WHERE pedido_id = ? AND enviado_en IS NULL
    """, (pedido_id,))
    db.execute("""
        UPDATE pedidos SET cerrado = 1, hora_cierre = datetime('now', 'localtime')
        WHERE id = ?
    """, (pedido_id,))
    db.commit()
    flash("Cuenta cerrada. Mesa liberada.", "ok")
    return redirect(url_for("salon"))


# ---------------------------------------------------------------
# COCINA y BARRA: comandas pendientes y botón LISTO
# Es la misma pantalla para las dos: la cocina ve la comida y la barra ve las bebidas.
# ---------------------------------------------------------------

SECTORES = {   # sector -> (título, ícono)
    "cocina": ("Cocina", "🍳"),
    "barra":  ("Barra",  "🍸"),
}


def comandas_pendientes(turno_id, sector="cocina"):
    """Lo que la cocina (comida) o la barra (bebidas) todavía no despachó.
    Una comanda = lo que un mozo mandó de una vez con "Enviar comanda".
    Van en ORDEN DE ENVÍO, como los papelitos: 38 manda 2 fernet, Tesla 2 mojitos,
    38 otro fernet -> tres comandas, en ese orden. Nadie se cuela."""
    filas = obtener_db().execute(f"""
        SELECT pedidos.id AS pedido_id, (CASE WHEN mesas.nombre IS NOT NULL AND clientes.nombre IS NOT NULL THEN mesas.nombre || ' · ' || clientes.nombre ELSE COALESCE(mesas.nombre, clientes.nombre) END) AS lugar,
               productos.nombre, detalle_pedido.cantidad, detalle_pedido.enviado_en, detalle_pedido.nota,
               detalle_pedido.id AS detalle_id, detalle_pedido.cargado_por
        FROM detalle_pedido
        JOIN pedidos   ON pedidos.id = detalle_pedido.pedido_id
        JOIN productos ON productos.id = detalle_pedido.producto_id
        JOIN categorias ON categorias.id = productos.categoria_id
        LEFT JOIN mesas    ON mesas.id = pedidos.mesa_id
        LEFT JOIN clientes ON clientes.id = pedidos.cliente_id
        WHERE pedidos.turno_id = ? AND {DESTINO} = ?
          AND detalle_pedido.enviado_en IS NOT NULL AND detalle_pedido.listo_en IS NULL
        ORDER BY detalle_pedido.enviado_en, detalle_pedido.id
    """, (turno_id, sector)).fetchall()

    comandas = {}   # (cuenta, hora de envío) -> comanda. Python mantiene el orden de llegada.
    for fila in filas:
        clave = (fila["pedido_id"], fila["enviado_en"])
        comanda = comandas.get(clave)
        if comanda is None:
            comanda = comandas[clave] = {
                "pedido_id": fila["pedido_id"], "lugar": fila["lugar"],
                "hora": fila["enviado_en"][11:16], "minutos": minutos_desde(fila["enviado_en"]),
                "mozo": fila["cargado_por"], "platos": [], "ids": []}
        comanda["platos"].append({"texto": f'{fila["cantidad"]}× {fila["nombre"]}', "nota": fila["nota"]})
        comanda["ids"].append(fila["detalle_id"])
        comanda["mozo"] = comanda["mozo"] or fila["cargado_por"]
    return list(comandas.values())


@app.route("/cocina")
def cocina():
    return pantalla_de_comandas("cocina")


@app.route("/barra")
def barra():
    return pantalla_de_comandas("barra")


def pantalla_de_comandas(sector):
    turno = turno_abierto()
    comandas = comandas_pendientes(turno["id"], sector) if turno else []
    titulo, icono = SECTORES[sector]
    return render_template("cocina.html", turno=turno, comandas=comandas,
                           sector=sector, titulo=titulo, icono=icono)


@app.route("/<sector>/<int:pedido_id>/listo", methods=["POST"])
def marcar_listo(sector, pedido_id):
    """UN toque: esa comanda queda lista. Solo esa: si la mesa 38 tiene otro fernet
    más atrás en la cola, ese sigue pendiente. El LISTO de la cocina no toca los tragos, y al revés."""
    if sector not in SECTORES:
        abort(404)
    ids = [int(x) for x in request.form.get("ids", "").split(",") if x.strip().isdigit()]
    db = obtener_db()
    for detalle_id in ids:
        db.execute(f"""
            UPDATE detalle_pedido SET listo_en = datetime('now', 'localtime'), aviso_visto = 0
            WHERE id = ? AND pedido_id = ? AND listo_en IS NULL
              AND producto_id IN (SELECT productos.id FROM productos
                                  JOIN categorias ON categorias.id = productos.categoria_id
                                  WHERE {DESTINO} = ?)
        """, (detalle_id, pedido_id, sector))
    db.commit()
    return redirect(url_for(sector))


MINUTOS_AVISO = 10   # el aviso se borra solo después de este tiempo


def avisos_comida_lista(turno_id):
    """Comida lista que nadie vio todavía (y de hace menos de MINUTOS_AVISO)."""
    filas = obtener_db().execute("""
        SELECT pedidos.id AS pedido_id, (CASE WHEN mesas.nombre IS NOT NULL AND clientes.nombre IS NOT NULL THEN mesas.nombre || ' · ' || clientes.nombre ELSE COALESCE(mesas.nombre, clientes.nombre) END) AS lugar,
               productos.nombre, detalle_pedido.cantidad, detalle_pedido.nota
        FROM detalle_pedido
        JOIN pedidos   ON pedidos.id = detalle_pedido.pedido_id
        JOIN productos ON productos.id = detalle_pedido.producto_id
        LEFT JOIN mesas    ON mesas.id = pedidos.mesa_id
        LEFT JOIN clientes ON clientes.id = pedidos.cliente_id
        WHERE pedidos.turno_id = ? AND detalle_pedido.aviso_visto = 0
          AND detalle_pedido.listo_en >= datetime('now', 'localtime', ?)
        ORDER BY detalle_pedido.listo_en
    """, (turno_id, f"-{MINUTOS_AVISO} minutes")).fetchall()

    avisos = {}
    for fila in filas:
        aviso = avisos.setdefault(fila["pedido_id"], {
            "pedido_id": fila["pedido_id"], "lugar": fila["lugar"], "platos": []})
        nota = f' ({fila["nota"]})' if fila["nota"] else ""
        aviso["platos"].append(f'{fila["cantidad"]}× {fila["nombre"]}{nota}')
    return list(avisos.values())


@app.route("/alertas.json")
def alertas():
    """La barra pregunta cada pocos segundos si hay comida lista (no hace falta recargar)."""
    turno = turno_abierto()
    return jsonify(avisos_comida_lista(turno["id"]) if turno else [])


# ---------------------------------------------------------------
# PERSONAL y EQUIPOS DE LA SEMANA
# ---------------------------------------------------------------

PUESTOS = ["MOZO", "COCINERO", "AYUDANTE DE COCINA", "BARTENDER", "ENCARGADO", "ENCARGADO/CAJERO"]
AREAS = ["Cocina", "Mozos", "Barra", "Caja"]  # el orden de tu nota del miércoles
DIAS_DE_TRABAJO = {3: "jueves", 4: "viernes", 5: "sábado"}   # weekday(): lunes = 0

# Cuánta gente puede trabajar por noche y por área. Si un día cambia, se cambia acá.
LIMITES = {
    3: {"Cocina": 2, "Mozos": 2, "Barra": 0, "Caja": 1},   # jueves  -> 5 (el de caja se hace cargo de la barra)
    4: {"Cocina": 3, "Mozos": 3, "Barra": 2, "Caja": 1},   # viernes -> 9 personas
    5: {"Cocina": 3, "Mozos": 3, "Barra": 2, "Caja": 1},   # sábado  -> 9 personas
}


def excede_limite(dia_semana, empleado_ids):
    """Devuelve un texto con el problema si alguna área se pasa del límite, o None si está bien."""
    limites = LIMITES.get(dia_semana)
    if not limites or not empleado_ids:
        return None
    marcas = ",".join("?" * len(empleado_ids))
    filas = obtener_db().execute(
        f"SELECT puesto FROM empleados WHERE id IN ({marcas})", list(empleado_ids)).fetchall()
    cantidad = {area: 0 for area in AREAS}
    for fila in filas:
        cantidad[area_de(fila["puesto"])] += 1
    for area in AREAS:
        if cantidad[area] > limites[area]:
            return f"{area}: {cantidad[area]} de {limites[area]} permitidos"
    return None


def area_de(puesto):
    """Agrupa los puestos como en tu nota: Cocina / Mozos / Barra / Caja."""
    if puesto in ("COCINERO", "AYUDANTE DE COCINA"):
        return "Cocina"
    if puesto == "MOZO":
        return "Mozos"
    if puesto == "ENCARGADO/CAJERO":
        return "Caja"
    return "Barra"


def empleados_por_area(solo_activos=True):
    filas = obtener_db().execute(
        "SELECT * FROM empleados" + (" WHERE activo = 1" if solo_activos else "") +
        " ORDER BY nombre"
    ).fetchall()
    grupos = {area: [] for area in AREAS}
    for fila in filas:
        grupos[area_de(fila["puesto"])].append(fila)
    return grupos


def equipo_del_turno(turno_id):
    filas = obtener_db().execute("""
        SELECT empleados.nombre, empleados.puesto
        FROM turno_empleados JOIN empleados ON empleados.id = turno_empleados.empleado_id
        WHERE turno_empleados.turno_id = ? ORDER BY empleados.nombre
    """, (turno_id,)).fetchall()
    grupos = {area: [] for area in AREAS}
    for fila in filas:
        grupos[area_de(fila["puesto"])].append(fila["nombre"])
    return grupos


@app.route("/personal", methods=["GET", "POST"])
def personal():
    db = obtener_db()
    if request.method == "POST":
        accion = request.form.get("accion")
        if accion == "pin":
            pin = request.form.get("pin", "").strip().replace(".", "")
            empleado_id = request.form.get("empleado_id", type=int)
            if pin == "":
                db.execute("UPDATE empleados SET pin_hash = NULL WHERE id = ?", (empleado_id,))
                db.commit()
                flash("PIN borrado: esa persona ya no puede entrar.", "ok")
            elif not pin_valido(pin):
                flash("El PIN tiene que ser de 4 números.", "error")
            else:
                db.execute("UPDATE empleados SET pin_hash = ? WHERE id = ?",
                           (generate_password_hash(pin), empleado_id))
                db.commit()
                flash("PIN guardado. Ya puede entrar desde su celular.", "ok")
        elif accion == "alternar":
            db.execute("UPDATE empleados SET activo = 1 - activo WHERE id = ?",
                       (request.form.get("empleado_id", type=int),))
            db.commit()
        elif accion == "editar":
            nombre = request.form.get("nombre", "").strip()
            puesto = request.form.get("puesto")
            pago = numero_del_formulario("pago")
            if not nombre or puesto not in PUESTOS or pago is None or pago <= 0:
                flash("Para editar, completá nombre, puesto y pago.", "error")
            else:
                # El pago nuevo vale para los turnos que vienen: los viejos guardaron su "foto".
                db.execute("""
                    UPDATE empleados SET nombre = ?, puesto = ?, pago_por_noche = ? WHERE id = ?
                """, (nombre, puesto, pago, request.form.get("empleado_id", type=int)))
                db.commit()
                flash(f"Datos de {nombre} actualizados.", "ok")
        else:
            nombre = request.form.get("nombre", "").strip()
            puesto = request.form.get("puesto")
            pago = numero_del_formulario("pago")
            if not nombre or puesto not in PUESTOS or pago is None or pago <= 0:
                flash("Completá nombre, puesto y pago por noche.", "error")
            else:
                db.execute("""
                    INSERT INTO empleados (nombre, puesto, pago_por_noche) VALUES (?, ?, ?)
                """, (nombre, puesto, pago))
                db.commit()
                flash(f"{nombre} agregado/a al personal.", "ok")
        return redirect(url_for("personal"))

    return render_template("personal.html", grupos=empleados_por_area(solo_activos=False),
                           puestos=PUESTOS)


HORA_CAMBIO_DE_NOCHE = 12   # antes del mediodía, todavía es "la noche de ayer" (el turno pasa la medianoche)


def fecha_de_la_noche():
    """La fecha de la noche de trabajo: si hay turno abierto, la del turno; si no, hoy,
    salvo que sea de madrugada (00:00 a 11:59), que es la noche de ayer.
    Así, el sábado a la 1 de la mañana sigue siendo "el viernes"."""
    turno = turno_abierto()
    if turno:
        return date.fromisoformat(turno["fecha"])
    ahora = datetime.now()
    return (ahora - timedelta(days=1)).date() if ahora.hour < HORA_CAMBIO_DE_NOCHE else ahora.date()


def jueves_de_la_semana(hoy):
    """El jueves de la semana que se está armando.
    De jueves a sábado: el de esta semana. De domingo a miércoles: el que viene."""
    if hoy.weekday() in (3, 4, 5):                      # jueves, viernes o sábado
        return hoy - timedelta(days=hoy.weekday() - 3)
    return hoy + timedelta(days=(3 - hoy.weekday()) % 7)


@app.route("/equipos", methods=["GET", "POST"])
def equipos():
    db = obtener_db()
    try:
        # Cualquier fecha que llegue se lleva al jueves de su semana (antes, una fecha que no era jueves daba error)
        elegida = date.fromisoformat(request.args.get("semana", ""))
        jueves = elegida - timedelta(days=(elegida.weekday() - 3) % 7)
    except ValueError:
        jueves = jueves_de_la_semana(fecha_de_la_noche())
    noches = [jueves + timedelta(days=i) for i in range(3)]   # jueves, viernes, sábado

    if request.method == "POST":
        # Primero revisamos los límites de TODAS las noches; si una se pasa, no se guarda nada.
        for noche in noches:
            elegidos_noche = [int(i) for i in request.form.getlist(noche.isoformat())]
            problema = excede_limite(noche.weekday(), elegidos_noche)
            if problema:
                flash(f"{DIAS_DE_TRABAJO[noche.weekday()].capitalize()}: hay gente de más "
                      f"({problema}). No se guardó nada.", "error")
                return redirect(url_for("equipos", semana=jueves.isoformat()))
        with db:
            for noche in noches:
                db.execute("DELETE FROM equipos WHERE fecha = ?", (noche.isoformat(),))
                for empleado_id in request.form.getlist(noche.isoformat()):
                    db.execute("INSERT OR IGNORE INTO equipos (fecha, empleado_id) VALUES (?, ?)",
                               (noche.isoformat(), int(empleado_id)))
        flash("Equipos guardados.", "ok")
        return redirect(url_for("equipos", semana=jueves.isoformat()))

    elegidos = {}
    for noche in noches:
        filas = db.execute("SELECT empleado_id FROM equipos WHERE fecha = ?",
                           (noche.isoformat(),)).fetchall()
        elegidos[noche.isoformat()] = {f["empleado_id"] for f in filas}

    grupos = empleados_por_area()

    # El texto para WhatsApp, con el mismo formato de tu nota.
    partes = []
    for noche in noches:
        lineas = [f"*{DIAS_DE_TRABAJO[noche.weekday()]} {noche.strftime('%d/%m')}:*"]
        for area in AREAS:
            nombres = [e["nombre"] for e in grupos[area] if e["id"] in elegidos[noche.isoformat()]]
            titulo = area
            # Las noches sin bartender (jueves), el de caja se hace cargo de la barra.
            if area == "Caja" and LIMITES.get(noche.weekday(), {}).get("Barra") == 0:
                titulo = "Caja y barra"
            if nombres:
                lineas.append(f"{titulo}:")
                lineas.extend(nombres)
                lineas.append("")
        if len(lineas) == 1:
            lineas.append("(sin armar)")
        partes.append("\n".join(lineas).strip())
    texto_whatsapp = "\n\n".join(partes)

    return render_template(
        "equipos.html", noches=noches, dias=DIAS_DE_TRABAJO, grupos=grupos, limites=LIMITES,
        elegidos=elegidos, texto_whatsapp=texto_whatsapp,
        anterior=(jueves - timedelta(days=7)).isoformat(),
        siguiente=(jueves + timedelta(days=7)).isoformat(),
    )


@app.route("/turno/equipo", methods=["GET", "POST"])
def equipo_de_hoy():
    """Cambios de último momento: alguien faltó o se sumó."""
    turno = turno_abierto()
    if not turno:
        flash("Primero hay que abrir el turno.", "error")
        return redirect(url_for("salon"))
    db = obtener_db()

    dia = date.fromisoformat(turno["fecha"]).weekday()

    if request.method == "POST":
        nuevos = {int(i) for i in request.form.getlist("empleado_id")}
        problema = excede_limite(dia, nuevos)
        if problema:
            flash(f"Hay gente de más ({problema}). No se guardó.", "error")
            return redirect(url_for("equipo_de_hoy"))
        actuales = {f["empleado_id"] for f in db.execute(
            "SELECT empleado_id FROM turno_empleados WHERE turno_id = ?", (turno["id"],))}
        for empleado_id in nuevos - actuales:
            db.execute("""
                INSERT INTO turno_empleados (turno_id, empleado_id, pago)
                SELECT ?, id, pago_por_noche FROM empleados WHERE id = ?
            """, (turno["id"], empleado_id))
        for empleado_id in actuales - nuevos:
            try:
                db.execute("DELETE FROM turno_empleados WHERE turno_id = ? AND empleado_id = ?",
                           (turno["id"], empleado_id))
            except sqlite3.IntegrityError:
                # Si ya tiene sueldo, adelanto o consumos cargados, la base no deja borrarlo.
                flash("No se puede sacar a alguien que ya tiene pagos o consumos en este turno.",
                      "error")
        db.commit()
        flash("Equipo de hoy actualizado.", "ok")
        return redirect(url_for("salon"))

    en_turno = {f["empleado_id"] for f in db.execute(
        "SELECT empleado_id FROM turno_empleados WHERE turno_id = ?", (turno["id"],))}
    return render_template("equipo_hoy.html", grupos=empleados_por_area(), en_turno=en_turno,
                           limites=LIMITES.get(dia, {}))


# ---------------------------------------------------------------
# SUELDOS: consumos, adelantos y pago (efectivo / transferencia / mitad y mitad)
# ---------------------------------------------------------------

FORMA_EFECTIVO = 1        # ids de formas_pago
FORMA_TRANSFERENCIA = 5


def liquidacion(turno_id):
    """Para cada persona del turno: pago de la noche, consumos, adelantos, lo que le queda
    por cobrar y cómo se le pagó. La cuenta de julio: 55.000 - 7.200 - 3.000 = 44.800."""
    db = obtener_db()
    personas = db.execute("""
        SELECT turno_empleados.id AS te_id, empleados.nombre, empleados.puesto,
               turno_empleados.pago, turno_empleados.saldo_anterior
        FROM turno_empleados JOIN empleados ON empleados.id = turno_empleados.empleado_id
        WHERE turno_empleados.turno_id = ?
        ORDER BY empleados.nombre
    """, (turno_id,)).fetchall()

    lista = []
    for p_ in personas:
        consumos = db.execute("""
            SELECT consumos_personal.id, productos.nombre, consumos_personal.cantidad,
                   consumos_personal.cantidad * consumos_personal.precio_cobrado AS total
            FROM consumos_personal JOIN productos ON productos.id = consumos_personal.producto_id
            WHERE consumos_personal.turno_empleados_id = ?
        """, (p_["te_id"],)).fetchall()
        adelantos = db.execute("SELECT id, monto, hora FROM adelantos WHERE turno_empleados_id = ?",
                               (p_["te_id"],)).fetchall()
        pagos = db.execute("""
            SELECT formas_pago.nombre AS forma, pagos_sueldo.monto
            FROM pagos_sueldo JOIN formas_pago ON formas_pago.id = pagos_sueldo.forma_pago_id
            WHERE pagos_sueldo.turno_empleados_id = ?
        """, (p_["te_id"],)).fetchall()

        total_consumos = sum(c["total"] for c in consumos)
        total_adelantos = sum(a["monto"] for a in adelantos)
        a_cobrar = p_["pago"] - total_consumos - total_adelantos - p_["saldo_anterior"]
        lista.append({
            **dict(p_), "area": area_de(p_["puesto"]),
            "consumos": consumos, "adelantos": adelantos, "pagos": pagos,
            "total_consumos": total_consumos, "total_adelantos": total_adelantos,
            "a_cobrar": a_cobrar, "pagado": bool(pagos),
        })
    return lista


@app.route("/sueldos")
def sueldos():
    turno = turno_abierto()
    if not turno:
        flash("Primero hay que abrir el turno.", "error")
        return redirect(url_for("salon"))
    personas = liquidacion(turno["id"])
    productos = obtener_db().execute("""
        SELECT id, nombre, CAST(precio AS INTEGER) AS precio FROM productos
        WHERE activo = 1 ORDER BY nombre
    """).fetchall()
    return render_template("sueldos.html", personas=personas, productos=productos,
                           sin_pagar=sum(1 for p in personas if not p["pagado"]))


def turno_empleado_del_turno(te_id):
    """Controla que esa persona sea del turno abierto (y que su sueldo no esté pagado)."""
    turno = turno_abierto()
    fila = obtener_db().execute(
        "SELECT * FROM turno_empleados WHERE id = ? AND turno_id = ?",
        (te_id, turno["id"] if turno else -1)).fetchone()
    if fila is None:
        abort(404)
    return fila


def ya_cobro(te_id):
    """Si ya se le pagó el sueldo, no se le pueden sumar ni sacar consumos o adelantos
    (no se le descontarían de ningún lado). Primero hay que deshacer el pago."""
    if obtener_db().execute("SELECT 1 FROM pagos_sueldo WHERE turno_empleados_id = ?", (te_id,)).fetchone():
        flash("Ya cobró: para cambiar consumos o adelantos, primero deshacé el pago del sueldo.", "error")
        return True
    return False


@app.route("/sueldos/<int:te_id>/consumo", methods=["POST"])
def cargar_consumo(te_id):
    turno_empleado_del_turno(te_id)
    if ya_cobro(te_id):
        return redirect(url_for("sueldos"))
    db = obtener_db()
    producto = db.execute("SELECT precio FROM productos WHERE id = ?",
                          (request.form.get("producto_id", type=int),)).fetchone()
    cantidad = request.form.get("cantidad", type=int) or 1
    if producto is None or cantidad < 1:
        flash("Elegí un producto.", "error")
    else:
        # El personal paga la mitad (regla del bar). Se guarda el precio de hoy, ya con descuento.
        db.execute("""
            INSERT INTO consumos_personal (turno_empleados_id, producto_id, cantidad, precio_cobrado, hora)
            VALUES (?, ?, ?, ?, datetime('now', 'localtime'))
        """, (te_id, request.form.get("producto_id", type=int), cantidad, int(producto["precio"]) // 2))
        db.commit()
    return redirect(url_for("sueldos"))


@app.route("/sueldos/<int:te_id>/adelanto", methods=["POST"])
def cargar_adelanto(te_id):
    turno_empleado_del_turno(te_id)
    if ya_cobro(te_id):
        return redirect(url_for("sueldos"))
    monto = numero_del_formulario("monto")
    if monto is None or monto <= 0:
        flash("El adelanto tiene que ser un número mayor a 0.", "error")
    else:
        db = obtener_db()
        db.execute("""
            INSERT INTO adelantos (turno_empleados_id, monto, hora)
            VALUES (?, ?, strftime('%H:%M', 'now', 'localtime'))
        """, (te_id, monto))
        db.commit()
    return redirect(url_for("sueldos"))


@app.route("/sueldos/<int:te_id>/borrar/<tipo>/<int:item_id>", methods=["POST"])
def borrar_consumo_o_adelanto(te_id, tipo, item_id):
    turno_empleado_del_turno(te_id)
    if ya_cobro(te_id):
        return redirect(url_for("sueldos"))
    tabla = {"consumo": "consumos_personal", "adelanto": "adelantos"}.get(tipo)
    if tabla is None:
        abort(400)
    db = obtener_db()
    db.execute(f"DELETE FROM {tabla} WHERE id = ? AND turno_empleados_id = ?", (item_id, te_id))
    db.commit()
    return redirect(url_for("sueldos"))


@app.route("/sueldos/<int:te_id>/pagar", methods=["POST"])
def pagar_sueldo(te_id):
    """Registra CÓMO se le pagó: todo en efectivo, todo por transferencia o mitad y mitad.
    El efectivo sale de la caja (resta en el cierre); la transferencia la hace el dueño."""
    turno_empleado_del_turno(te_id)
    turno = turno_abierto()
    persona = next(p for p in liquidacion(turno["id"]) if p["te_id"] == te_id)
    if persona["pagado"]:
        flash(f'{persona["nombre"]} ya cobró.', "error")
        return redirect(url_for("sueldos"))

    monto = persona["a_cobrar"]
    forma = request.form.get("forma")
    if monto <= 0:
        # No le queda nada para cobrar: igual se anota que se liquidó (pago de $0),
        # así el cierre no dice "sin cobrar" para siempre.
        partes = [(FORMA_EFECTIVO, 0)]
    elif forma == "efectivo":
        partes = [(FORMA_EFECTIVO, monto)]
    elif forma == "transferencia":
        partes = [(FORMA_TRANSFERENCIA, monto)]
    elif forma == "mitad":
        efectivo = monto // 2
        partes = [(FORMA_EFECTIVO, efectivo), (FORMA_TRANSFERENCIA, monto - efectivo)]
    else:
        abort(400)

    db = obtener_db()
    with db:
        for forma_id, parte in partes:
            db.execute("""
                INSERT INTO pagos_sueldo (turno_empleados_id, forma_pago_id, monto, liquidado_en_cero)
                VALUES (?, ?, ?, ?)
            """, (te_id, forma_id, parte, 1 if monto <= 0 else 0))
    if monto <= 0:
        flash(f'{persona["nombre"]} no tiene nada para cobrar esta noche '
              f'(sus consumos y adelantos cubren el pago). Queda como liquidado.', "ok")
    else:
        flash(f'Sueldo de {persona["nombre"]} registrado: {formato_plata(monto)}.', "ok")
    return redirect(url_for("sueldos"))


@app.route("/sueldos/<int:te_id>/deshacer", methods=["POST"])
def deshacer_pago_sueldo(te_id):
    turno_empleado_del_turno(te_id)
    db = obtener_db()
    db.execute("DELETE FROM pagos_sueldo WHERE turno_empleados_id = ?", (te_id,))
    db.commit()
    flash("Pago deshecho: podés volver a elegir cómo cobra.", "ok")
    return redirect(url_for("sueldos"))


# ---------------------------------------------------------------
# PROPINAS: se reparte entre todo el equipo, redondeado al mil más cercano
# ---------------------------------------------------------------

FORMA_VIRTUAL = FORMA_TRANSFERENCIA   # la propina virtual se guarda con una forma no-efectivo


def redondear_al_mil(monto):
    """Al mil más cercano: 5.640 -> 6.000 · 5.200 -> 5.000 · 6.900 -> 7.000 (500 o más, para arriba)."""
    return int((monto + 500) // 1000 * 1000)


def estado_propina(turno_id):
    db = obtener_db()
    def suma(efectivo, de_cobros):
        return db.execute(f"""
            SELECT COALESCE(SUM(propinas.monto), 0) FROM propinas
            JOIN formas_pago ON formas_pago.id = propinas.forma_pago_id
            WHERE propinas.turno_id = ? AND formas_pago.es_efectivo = ?
              AND propinas.pago_id IS {'NOT ' if de_cobros else ''}NULL
        """, (turno_id, efectivo)).fetchone()[0]
    sueltas = {"efectivo": suma(1, False), "virtual": suma(0, False)}       # cargadas a mano
    de_cobros = {"efectivo": suma(1, True), "virtual": suma(0, True)}      # "agregá el 10%"
    efectivo = sueltas["efectivo"] + de_cobros["efectivo"]
    virtual = sueltas["virtual"] + de_cobros["virtual"]
    reparto = db.execute("SELECT * FROM repartos_propina WHERE turno_id = ?", (turno_id,)).fetchone()
    datos = {"efectivo": efectivo, "virtual": virtual, "total": efectivo + virtual, "reparto": reparto,
             "sueltas": sueltas, "de_cobros": de_cobros}
    if reparto:
        # ¿Cambió algo desde que se repartió? (entró otra propina con un cobro, o cambió el equipo)
        personas_hoy = db.execute("SELECT COUNT(*) FROM turno_empleados WHERE turno_id = ?",
                                  (turno_id,)).fetchone()[0]
        datos["desactualizado"] = (
            personas_hoy != reparto["personas"]
            or redondear_al_mil(datos["total"] / reparto["personas"]) != reparto["por_persona"])
        repartido = reparto["personas"] * reparto["por_persona"]
        datos["repartido"] = repartido
        datos["redondeo"] = repartido - datos["total"]        # + pone la caja / - queda en la caja
        # Lo que la caja pone en efectivo: todo lo repartido menos lo que ya había en efectivo.
        datos["desde_caja"] = repartido - efectivo
    return datos


@app.route("/propinas", methods=["GET", "POST"])
def propinas():
    turno = turno_abierto()
    if not turno:
        flash("Primero hay que abrir el turno.", "error")
        return redirect(url_for("salon"))
    db = obtener_db()
    equipo = db.execute("""
        SELECT empleados.nombre, empleados.puesto FROM turno_empleados
        JOIN empleados ON empleados.id = turno_empleados.empleado_id
        WHERE turno_empleados.turno_id = ? ORDER BY empleados.nombre
    """, (turno["id"],)).fetchall()

    if request.method == "POST":
        efectivo = numero_del_formulario("efectivo") or 0
        virtual = numero_del_formulario("virtual") or 0
        cobros = estado_propina(turno["id"])["de_cobros"]
        if efectivo < 0 or virtual < 0 or efectivo + virtual + cobros["efectivo"] + cobros["virtual"] == 0:
            flash("Cargá la propina en efectivo, la virtual, o las dos.", "error")
        elif not equipo:
            flash("No hay equipo cargado en el turno para repartir.", "error")
        else:
            total = efectivo + virtual + cobros["efectivo"] + cobros["virtual"]
            por_persona = redondear_al_mil(total / len(equipo))
            with db:   # todo junto: o se guarda el reparto completo o nada
                # Solo se reemplazan las cargadas a mano; las de los cobros quedan.
                db.execute("DELETE FROM propinas WHERE turno_id = ? AND pago_id IS NULL", (turno["id"],))
                for forma, monto in ((FORMA_EFECTIVO, efectivo), (FORMA_VIRTUAL, virtual)):
                    if monto:
                        db.execute("INSERT INTO propinas (turno_id, forma_pago_id, monto) VALUES (?, ?, ?)",
                                   (turno["id"], forma, monto))
                db.execute("""
                    INSERT OR REPLACE INTO repartos_propina (turno_id, personas, por_persona)
                    VALUES (?, ?, ?)
                """, (turno["id"], len(equipo), por_persona))
            flash(f"Propina repartida: {formato_plata(por_persona)} para cada uno.", "ok")
        return redirect(url_for("propinas"))

    return render_template("propinas.html", p=estado_propina(turno["id"]), equipo=equipo,
                           area_de=area_de)


# ---------------------------------------------------------------
# Pantalla 4: GASTOS
# ---------------------------------------------------------------

# "Redondeo propina" ya no es un gasto: el redondeo se cuenta solo en 💰 Propinas y en el cierre
# (cargarlo también acá lo descontaba dos veces). Los gastos viejos con ese tipo se siguen viendo.
TIPOS_DE_GASTO = ["Proveedor", "Insumos", "Otro"]


@app.route("/gastos", methods=["GET", "POST"])
def gastos():
    turno = turno_abierto()
    if not turno:
        flash("Primero hay que abrir el turno.", "error")
        return redirect(url_for("salon"))
    db = obtener_db()

    if request.method == "POST":
        accion = request.form.get("accion", "agregar")
        gasto_id = request.form.get("gasto_id", type=int)

        if accion == "eliminar":
            # Solo gastos del turno abierto: los de noches cerradas no se tocan.
            db.execute("DELETE FROM gastos WHERE id = ? AND turno_id = ?", (gasto_id, turno["id"]))
            db.commit()
            flash("Gasto eliminado.", "ok")
            return redirect(url_for("gastos"))

        tipo = request.form.get("tipo", "")
        descripcion = request.form.get("descripcion", "").strip()
        monto = numero_del_formulario("monto")
        if tipo not in TIPOS_DE_GASTO or not descripcion or monto is None or monto <= 0:
            flash("Completá tipo, descripción y un monto mayor a 0.", "error")
        elif accion == "editar":
            db.execute("""
                UPDATE gastos SET tipo = ?, descripcion = ?, monto = ?
                WHERE id = ? AND turno_id = ?
            """, (tipo, descripcion, monto, gasto_id, turno["id"]))
            db.commit()
            flash("Gasto corregido.", "ok")
        else:
            db.execute("""
                INSERT INTO gastos (turno_id, tipo, descripcion, monto) VALUES (?, ?, ?, ?)
            """, (turno["id"], tipo, descripcion, monto))
            db.commit()
            flash("Gasto cargado.", "ok")
        return redirect(url_for("gastos"))   # patrón "POST → redirect": evita cargar 2 veces si recargan

    lista = db.execute("SELECT * FROM gastos WHERE turno_id = ? ORDER BY id DESC",
                       (turno["id"],)).fetchall()
    return render_template("gastos.html", gastos=lista, tipos=TIPOS_DE_GASTO,
                           total=sum(g_["monto"] for g_ in lista))


# ---------------------------------------------------------------
# Pantalla 5: CIERRE DE CAJA
# ---------------------------------------------------------------

def calcular_cierre(turno_id):
    """La misma fórmula del README:
    efectivo esperado = caja inicial + cobros en efectivo − gastos
                        − sueldos en efectivo − adelantos"""
    db = obtener_db()
    uno = lambda sql: db.execute(sql, (turno_id,)).fetchone()[0] or 0

    datos = {
        "caja_inicial": uno("SELECT caja_inicial FROM turnos WHERE id = ?"),
        "cobros_efectivo": uno("""
            SELECT SUM(pagos.monto) FROM pagos
            JOIN pedidos ON pedidos.id = pagos.pedido_id
            JOIN formas_pago ON formas_pago.id = pagos.forma_pago_id
            WHERE pedidos.turno_id = ? AND formas_pago.es_efectivo = 1"""),
        "gastos": uno("SELECT SUM(monto) FROM gastos WHERE turno_id = ?"),
        "sueldos_efectivo": uno("""
            SELECT SUM(pagos_sueldo.monto) FROM pagos_sueldo
            JOIN turno_empleados ON turno_empleados.id = pagos_sueldo.turno_empleados_id
            JOIN formas_pago ON formas_pago.id = pagos_sueldo.forma_pago_id
            WHERE turno_empleados.turno_id = ? AND formas_pago.es_efectivo = 1"""),
        "adelantos": uno("""
            SELECT SUM(adelantos.monto) FROM adelantos
            JOIN turno_empleados ON turno_empleados.id = adelantos.turno_empleados_id
            WHERE turno_empleados.turno_id = ?"""),
        "mesas_abiertas": uno(
            "SELECT COUNT(*) FROM pedidos WHERE turno_id = ? AND cerrado = 0"),
        "sueldos_sin_pagar": uno("""
            SELECT COUNT(*) FROM turno_empleados
            WHERE turno_id = ? AND id NOT IN (SELECT turno_empleados_id FROM pagos_sueldo)"""),
    }
    # Propina: la caja pone la virtual y el redondeo para arriba (o se queda el sobrante).
    propina = estado_propina(turno_id)
    datos["propina_caja"] = propina.get("desde_caja", 0)
    # Avisos: propina cargada sin repartir, o repartida con datos viejos.
    datos["propina_sin_repartir"] = propina["total"] > 0 and not propina["reparto"]
    datos["propina_desactualizada"] = bool(propina.get("desactualizado"))
    datos["esperado"] = (datos["caja_inicial"] + datos["cobros_efectivo"] - datos["gastos"]
                         - datos["sueldos_efectivo"] - datos["adelantos"] - datos["propina_caja"])

    datos["por_forma"] = db.execute("""
        SELECT formas_pago.nombre AS forma, SUM(pagos.monto) AS total,
               SUM(pagos.recargo) AS recargo
        FROM pagos
        JOIN pedidos ON pedidos.id = pagos.pedido_id
        JOIN formas_pago ON formas_pago.id = pagos.forma_pago_id
        WHERE pedidos.turno_id = ?
        GROUP BY formas_pago.id ORDER BY formas_pago.id
    """, (turno_id,)).fetchall()
    datos["vendido"] = sum(f["total"] for f in datos["por_forma"])
    datos["recargos"] = sum(f["recargo"] for f in datos["por_forma"])
    return datos


def revision_cierre(turno_id):
    """Pistas para encontrar una diferencia de caja (lo que en julio hicimos a mano).

    - pagaron_distinto: cuentas cerradas que pagaron de más o de menos (el caso del Sillón).
    - candidatos: cada gasto, sueldo, adelanto y pago con su monto. Si la diferencia de la caja
      es IGUAL a uno de ellos, probablemente ese movimiento está mal cargado (el caso de los
      $33.000 de tu plata cargados como gasto). La comparación la hace la página mientras
      escribís el efectivo contado.
    - control_posnet: lo que tiene que decir el cierre del posnet y de la app de QR."""
    db = obtener_db()

    pagaron_distinto = db.execute("""
        SELECT * FROM (
            SELECT pedidos.id, (CASE WHEN mesas.nombre IS NOT NULL AND clientes.nombre IS NOT NULL THEN mesas.nombre || ' · ' || clientes.nombre ELSE COALESCE(mesas.nombre, clientes.nombre) END) AS lugar,
                   (SELECT COALESCE(SUM(cantidad * precio_unitario), 0) FROM detalle_pedido
                    WHERE pedido_id = pedidos.id) - pedidos.descuento AS debia,
                   (SELECT COALESCE(SUM(monto), 0) FROM pagos
                    WHERE pedido_id = pedidos.id) AS pago
            FROM pedidos
            LEFT JOIN mesas ON mesas.id = pedidos.mesa_id
            LEFT JOIN clientes ON clientes.id = pedidos.cliente_id
            WHERE pedidos.turno_id = ? AND pedidos.cerrado = 1
        ) WHERE debia <> pago
    """, (turno_id,)).fetchall()
    pagaron_distinto = [dict(fila) for fila in pagaron_distinto]   # dict: para pasarlo a la página

    candidatos = []
    for g_ in db.execute("SELECT tipo, descripcion, monto FROM gastos WHERE turno_id = ?",
                         (turno_id,)):
        candidatos.append({"clase": "gasto", "monto": g_["monto"],
                           "texto": f'el gasto «{g_["descripcion"]}»'})
    for p_ in db.execute("""
        SELECT (CASE WHEN mesas.nombre IS NOT NULL AND clientes.nombre IS NOT NULL THEN mesas.nombre || ' · ' || clientes.nombre ELSE COALESCE(mesas.nombre, clientes.nombre) END) AS lugar, formas_pago.nombre AS forma,
               formas_pago.es_efectivo, pagos.monto
        FROM pagos
        JOIN pedidos ON pedidos.id = pagos.pedido_id
        JOIN formas_pago ON formas_pago.id = pagos.forma_pago_id
        LEFT JOIN mesas ON mesas.id = pedidos.mesa_id
        LEFT JOIN clientes ON clientes.id = pedidos.cliente_id
        WHERE pedidos.turno_id = ?
    """, (turno_id,)):
        candidatos.append({
            "clase": "pago_efectivo" if p_["es_efectivo"] else "pago_otro",
            "monto": p_["monto"], "forma": p_["forma"],
            "texto": f'el pago de {p_["lugar"]} ({p_["forma"]})'})
    for s_ in db.execute("""
        SELECT empleados.nombre, pagos_sueldo.monto FROM pagos_sueldo
        JOIN turno_empleados ON turno_empleados.id = pagos_sueldo.turno_empleados_id
        JOIN empleados ON empleados.id = turno_empleados.empleado_id
        JOIN formas_pago ON formas_pago.id = pagos_sueldo.forma_pago_id
        WHERE turno_empleados.turno_id = ? AND formas_pago.es_efectivo = 1
    """, (turno_id,)):
        candidatos.append({"clase": "sueldo", "monto": s_["monto"],
                           "texto": f'el sueldo en efectivo de {s_["nombre"]}'})
    for a_ in db.execute("""
        SELECT empleados.nombre, adelantos.monto FROM adelantos
        JOIN turno_empleados ON turno_empleados.id = adelantos.turno_empleados_id
        JOIN empleados ON empleados.id = turno_empleados.empleado_id
        WHERE turno_empleados.turno_id = ?
    """, (turno_id,)):
        candidatos.append({"clase": "adelanto", "monto": a_["monto"],
                           "texto": f'el adelanto de {a_["nombre"]}'})

    control_posnet = db.execute("""
        SELECT formas_pago.nombre AS forma,
               SUM(pagos.monto + pagos.recargo
                   + (SELECT COALESCE(SUM(monto), 0) FROM propinas WHERE propinas.pago_id = pagos.id)) AS total
        FROM pagos
        JOIN pedidos ON pedidos.id = pagos.pedido_id
        JOIN formas_pago ON formas_pago.id = pagos.forma_pago_id
        WHERE pedidos.turno_id = ? AND formas_pago.es_efectivo = 0
        GROUP BY formas_pago.id ORDER BY formas_pago.id
    """, (turno_id,)).fetchall()

    gastos = db.execute("SELECT tipo, descripcion, monto FROM gastos WHERE turno_id = ? ORDER BY id",
                        (turno_id,)).fetchall()

    return {"pagaron_distinto": pagaron_distinto, "candidatos": candidatos,
            "control_posnet": control_posnet, "gastos": gastos}


def turnos_cerrados():
    return obtener_db().execute("""
        SELECT turnos.id, turnos.fecha, cierres.efectivo_total
        FROM turnos JOIN cierres ON cierres.turno_id = turnos.id
        ORDER BY turnos.id DESC LIMIT 10
    """).fetchall()


@app.route("/cierre", methods=["GET", "POST"])
def cierre():
    turno = turno_abierto()
    if not turno:
        anteriores = turnos_cerrados()
        if anteriores:   # sin turno abierto, mostramos el último cierre
            return redirect(url_for("ver_cierre", turno_id=anteriores[0]["id"]))
        flash("No hay un turno abierto para cerrar.", "error")
        return redirect(url_for("salon"))
    datos = calcular_cierre(turno["id"])

    if request.method == "POST":
        contado = numero_del_formulario("efectivo_contado")
        if datos["mesas_abiertas"]:
            flash("Todavía hay cuentas abiertas: cobralas antes de cerrar.", "error")
        elif contado is None or contado < 0:
            flash("Escribí el efectivo contado.", "error")
        else:
            db = obtener_db()
            # Las dos cosas juntas: o se guardan ambas, o ninguna (transacción).
            with db:
                db.execute("""
                    INSERT INTO cierres (turno_id, efectivo_total, observaciones)
                    VALUES (?, ?, ?)
                """, (turno["id"], contado, request.form.get("observaciones") or None))
                db.execute("""
                    UPDATE turnos SET hora_fin = strftime('%H:%M', 'now', 'localtime')
                    WHERE id = ?
                """, (turno["id"],))
            try:
                hacer_copia("cierre")
            except Exception:
                flash("⚠️ No se pudo hacer la copia de seguridad del cierre. Hacela a mano en 💾 Copias.", "error")
            diferencia = contado - datos["esperado"]
            flash(f"Turno cerrado. Diferencia: {formato_plata(diferencia)}",
                  "ok" if diferencia == 0 else "error")
            return redirect(url_for("ver_cierre", turno_id=turno["id"]))
        return redirect(url_for("cierre"))

    return render_template("cierre.html", turno=turno, d=datos, r=revision_cierre(turno["id"]),
                           contado=None, anteriores=turnos_cerrados())


# =====================================================================
# COPIAS DE SEGURIDAD (backups)
# Una copia completa de la base (bar.db) en la carpeta "copias":
#   - al abrir el sistema,
#   - al cerrar la caja,
#   - y cada hora mientras se trabaja (si alguien guardó algo).
# Se guardan las últimas COPIAS_A_GUARDAR (de inicio, automáticas y a mano); las más viejas
# se borran solas. Las de CIERRE y las de "antes de borrar" no se borran nunca (pesan poco).
# Si la compu se rompe o la base se daña, se recupera con la última copia
# (ver README: "Cómo recuperar una copia").
# =====================================================================
CARPETA_COPIAS = Path(__file__).parent / "copias"
COPIAS_A_GUARDAR = 60
MINUTOS_ENTRE_COPIAS = 60


def hacer_copia(motivo):
    """Copia la base de forma segura (aunque alguien esté cargando algo en ese momento)."""
    CARPETA_COPIAS.mkdir(exist_ok=True)
    nombre = datetime.now().strftime("bar_%Y-%m-%d_%H-%M-%S") + f"_{motivo}.db"
    origen = abrir_base()
    destino = sqlite3.connect(CARPETA_COPIAS / nombre)
    with destino:
        origen.backup(destino)       # la forma segura de SQLite: no copia "a medias"
    destino.close()
    origen.close()
    # Borrar las más viejas (menos las de cierre y las de antes de borrar)
    copias = sorted(c for c in CARPETA_COPIAS.glob("bar_*.db")
                    if not c.stem.endswith(("_cierre", "_antes-de-borrar")))
    for vieja in copias[:-COPIAS_A_GUARDAR]:
        vieja.unlink()
    return nombre


copia_en_curso = threading.Lock()


def copia_automatica_aparte():
    """La copia de cada hora se hace en otro hilo: el mozo que tocó un botón no espera."""
    if not copia_en_curso.acquire(blocking=False):
        return              # ya hay una copia haciéndose
    def trabajo():
        try:
            hacer_copia("automatica")
        except Exception:
            pass            # una copia que falla nunca debe trabar la atención
        finally:
            copia_en_curso.release()
    threading.Thread(target=trabajo, daemon=True).start()


def listar_copias():
    copias = []
    for archivo in sorted(CARPETA_COPIAS.glob("bar_*.db"), reverse=True) if CARPETA_COPIAS.exists() else []:
        partes = archivo.stem.split("_")      # bar, fecha, hora, motivo
        copias.append({
            "archivo": archivo.name,
            "fecha": datetime.strptime(partes[1] + " " + partes[2], "%Y-%m-%d %H-%M-%S"),
            "motivo": partes[3] if len(partes) > 3 else "",
            "kb": max(1, archivo.stat().st_size // 1024),
        })
    return copias


@app.after_request
def copia_cada_hora(respuesta):
    """Después de guardar algo (un POST), si la última copia tiene más de una hora, hace otra."""
    if request.method == "POST" and Path(RUTA_BASE).exists():
        try:
            ultima = max((c.stat().st_mtime for c in CARPETA_COPIAS.glob("bar_*.db")), default=0)
            if datetime.now().timestamp() - ultima > MINUTOS_ENTRE_COPIAS * 60:
                copia_automatica_aparte()
        except Exception:
            pass        # una copia que falla nunca debe trabar la atención
    return respuesta


MOTIVOS = {"inicio": "🔌 Al abrir el sistema", "cierre": "📊 Al cerrar la caja",
           "automatica": "⏱️ Automática (cada hora)", "manual": "✋ Hecha a mano",
           "antes-de-borrar": "🧹 Antes de reiniciar la demo"}


# =====================================================================
# STOCK (barra): lo que se vende por unidad y las botellas.
#   - Cada "insumo" (una cerveza, una botella de fernet) está unido a los productos de
#     la carta que lo usan. Lo que se ENVÍA en una comanda se descuenta solo.
#   - Botellas: se cuentan en tragos ("de una botella de Fernet salen 10 tragos").
#   - El stock NO se guarda como un número que se va restando: se calcula
#     (último conteo + compras − lo que salió en comandas desde ese conteo).
#     Así, si el encargado saca algo de una cuenta, vuelve al stock solo.
#   - CONTEO: contás lo que hay de verdad y el sistema te dice la diferencia
#     ("faltan 2 botellas de Fernet"), como el cierre de caja pero con mercadería.
# =====================================================================
CATEGORIAS_POR_UNIDAD = ["Cervezas", "Gaseosas", "Vinos tintos", "Vinos blancos", "Vinos espumantes"]
HECHOS_EN_EL_BAR = ["Jugo de naranja", "Limonada", "Pomelada", "Copa de vino"]   # no se cuentan por unidad


def consumo_entre(insumo_id, desde, hasta):
    """Lo que salió en comandas entre dos momentos: (porciones, botellas enteras)."""
    fila = obtener_db().execute("""
        SELECT COALESCE(SUM(CASE WHEN insumo_productos.entera = 0
                                 THEN detalle_pedido.cantidad * insumo_productos.porciones END), 0) AS porciones,
               COALESCE(SUM(CASE WHEN insumo_productos.entera = 1 THEN detalle_pedido.cantidad END), 0) AS enteras
        FROM detalle_pedido
        JOIN insumo_productos ON insumo_productos.producto_id = detalle_pedido.producto_id
        WHERE insumo_productos.insumo_id = ? AND detalle_pedido.enviado_en > ? AND detalle_pedido.enviado_en <= ?
    """, (insumo_id, desde, hasta)).fetchone()
    # Lo que tomó el personal (cargado en Sueldos) también sale del stock
    personal = obtener_db().execute("""
        SELECT COALESCE(SUM(CASE WHEN insumo_productos.entera = 0
                                 THEN consumos_personal.cantidad * insumo_productos.porciones END), 0) AS porciones,
               COALESCE(SUM(CASE WHEN insumo_productos.entera = 1 THEN consumos_personal.cantidad END), 0) AS enteras
        FROM consumos_personal
        JOIN insumo_productos ON insumo_productos.producto_id = consumos_personal.producto_id
        WHERE insumo_productos.insumo_id = ? AND consumos_personal.hora > ? AND consumos_personal.hora <= ?
    """, (insumo_id, desde, hasta)).fetchone()
    return fila["porciones"] + personal["porciones"], fila["enteras"] + personal["enteras"]


def entradas_entre(insumo_id, desde, hasta):
    """Compras y ajustes (roturas, cortesías: van en negativo) entre dos momentos."""
    return obtener_db().execute("""
        SELECT COALESCE(SUM(envases), 0) FROM movimientos_stock
        WHERE insumo_id = ? AND tipo IN ('compra', 'ajuste') AND fecha > ? AND fecha <= ?
    """, (insumo_id, desde, hasta)).fetchone()[0]


AHORA_LEJANO = "9999-12-31 23:59:59"


def rindes_de(insumo_id):
    """Para una botella: entre cada par de conteos, cuántos tragos (o copas) salieron por botella.
    Botellas usadas = las que había + las que llegaron ± ajustes − las que hay.
    Si algún producto vende la botella ENTERA (un vino), esas se restan antes."""
    conteos = obtener_db().execute("""
        SELECT fecha, envases FROM movimientos_stock
        WHERE insumo_id = ? AND tipo = 'conteo' ORDER BY fecha, id
    """, (insumo_id,)).fetchall()
    periodos = []
    for antes, despues in zip(conteos, conteos[1:]):
        usadas = antes["envases"] + entradas_entre(insumo_id, antes["fecha"], despues["fecha"]) - despues["envases"]
        porciones, enteras = consumo_entre(insumo_id, antes["fecha"], despues["fecha"])
        para_porciones = usadas - enteras
        periodos.append({
            "desde": antes["fecha"], "hasta": despues["fecha"], "usadas": usadas, "enteras": enteras,
            "porciones": porciones, "para_porciones": para_porciones,
            "rinde": porciones / para_porciones if para_porciones >= 0.2 and porciones else None,
        })
    return periodos


def rinde_promedio(periodos):
    """Promedio de los últimos 6 períodos con datos (pesado por botellas usadas)."""
    validos = [p for p in periodos if p["rinde"]][-6:]
    botellas = sum(p["para_porciones"] for p in validos)
    return sum(p["porciones"] for p in validos) / botellas if botellas else None


MOTIVO_COPAS = "🍷 Abierta para copas"


def insumo_de_copas():
    """La botella de la que salen las copas de vino (la que tiene unida la 'Copa de vino')."""
    return obtener_db().execute("""
        SELECT insumos.* FROM insumos
        JOIN insumo_productos ON insumo_productos.insumo_id = insumos.id
        JOIN productos ON productos.id = insumo_productos.producto_id
        WHERE insumos.activo = 1 AND insumos.tipo = 'botella' AND productos.es_copa_de_vino = 1
        LIMIT 1
    """).fetchone()


def stock_de(insumo):
    """Cuántos envases debería haber ahora. Para botellas sin rinde todavía: None (hay que contar)."""
    db = obtener_db()
    conteo = db.execute("""
        SELECT fecha, envases FROM movimientos_stock
        WHERE insumo_id = ? AND tipo = 'conteo' ORDER BY fecha DESC, id DESC LIMIT 1
    """, (insumo["id"],)).fetchone()
    desde = conteo["fecha"] if conteo else ""
    base = (conteo["envases"] if conteo else 0) + entradas_entre(insumo["id"], desde, AHORA_LEJANO)
    porciones, enteras = consumo_entre(insumo["id"], desde, AHORA_LEJANO)
    if insumo["tipo"] == "unidad":
        return base - porciones - enteras
    rinde = rinde_promedio(rindes_de(insumo["id"]))
    if rinde is None:
        return None if porciones else base - enteras
    return base - enteras - porciones / rinde


def lista_de_stock():
    db = obtener_db()
    insumos = db.execute("""
        SELECT insumos.*, (SELECT COUNT(*) FROM insumo_productos WHERE insumo_id = insumos.id) AS productos
        FROM insumos WHERE activo = 1 ORDER BY tipo DESC, nombre
    """).fetchall()
    lista = []
    for i in insumos:
        hay = stock_de(i)
        extra = {}
        if i["tipo"] == "botella":
            extra["rinde"] = rinde_promedio(rindes_de(i["id"]))
            ultimo = db.execute("SELECT MAX(fecha) FROM movimientos_stock WHERE insumo_id = ? AND tipo = 'conteo'",
                                (i["id"],)).fetchone()[0] or ""
            extra["desde_conteo"] = consumo_entre(i["id"], ultimo, AHORA_LEJANO)[0]
        lista.append({**dict(i), **extra, "hay": hay, "bajo": hay is not None and hay <= i["minimo"]})
    return lista


def formato_envases(cantidad, tipo):
    """3 -> '3'; 3.4 botellas -> '3,4'. Siempre con coma, como se escribe acá."""
    if cantidad is None:
        return "?"
    if tipo == "unidad":
        return f"{round(cantidad):,}".replace(",", ".")
    return f"{cantidad:.1f}".replace(".", ",")


app.jinja_env.filters["envases"] = formato_envases


def numero_decimal(campo):
    """Lee '3,5' o '3.5' o '3'. None si está vacío o no es un número."""
    texto = request.form.get(campo, "").strip().replace(",", ".")
    if texto == "":
        return None
    try:
        return float(texto)
    except ValueError:
        return None


# ---------- 🛒 Lista para el almacén ----------
DIAS_PARA_PROMEDIO = 14     # se mira lo que se usó en las últimas 2 semanas
DIAS_A_CUBRIR = 7           # se sugiere comprar para que alcance una semana (+ el mínimo)


def uso_por_semana(insumo, rinde):
    """Cuántos envases se usan por semana, según lo vendido en las últimas 2 semanas.
    Si todavía hay menos datos (recién se empezó), se calcula con los días que hay."""
    db = obtener_db()
    primer_conteo = db.execute("SELECT MIN(fecha) FROM movimientos_stock WHERE insumo_id = ? AND tipo = 'conteo'",
                               (insumo["id"],)).fetchone()[0]
    if not primer_conteo:
        return None
    desde = max(primer_conteo, (datetime.now() - timedelta(days=DIAS_PARA_PROMEDIO)).strftime("%Y-%m-%d %H:%M:%S"))
    # Nunca menos de una semana: el bar abre 3 noches, así que un viernes solo ×7 exageraría.
    dias = max(7.0, (datetime.now() - datetime.strptime(desde, "%Y-%m-%d %H:%M:%S")).total_seconds() / 86400)
    porciones, enteras = consumo_entre(insumo["id"], desde, AHORA_LEJANO)
    if insumo["tipo"] == "unidad":
        usados = porciones + enteras
    elif rinde:
        usados = enteras + porciones / rinde
    else:
        return None          # botella sin rinde todavía: no se puede saber cuánto se usa
    return usados / dias * 7


def lista_para_comprar():
    lista = []
    for i in lista_de_stock():
        if i["hay"] is None:
            continue
        semana = uso_por_semana(i, i.get("rinde"))
        objetivo = (semana or 0) * DIAS_A_CUBRIR / 7 + i["minimo"]
        comprar = math.ceil(objetivo - i["hay"] - 0.05)     # botellas y unidades: enteras
        if comprar > 0:
            lista.append({**i, "semana": semana, "comprar": comprar})
    # primero lo que ya está bajo el mínimo, después lo que más se usa
    lista.sort(key=lambda x: (not x["bajo"], -(x["semana"] or 0)))
    return lista


@app.route("/stock/lista")
def lista_almacen():
    lista = lista_para_comprar()
    texto = "🛒 Lista para el almacén (" + datetime.now().strftime("%d/%m") + ")\n" + "\n".join(
        f"- {x['comprar']} {'bot.' if x['tipo'] == 'botella' else 'u.'} {x['nombre']}" for x in lista)
    sin_rinde = [i["nombre"] for i in lista_de_stock() if i["tipo"] == "botella" and not i.get("rinde")]
    return render_template("stock_lista.html", lista=lista, texto=texto, sin_rinde=sin_rinde)


@app.route("/stock")
def stock():
    lista = lista_de_stock()
    return render_template("stock.html", lista=lista, bajos=[i for i in lista if i["bajo"]])


@app.route("/stock/<modo>", methods=["GET", "POST"])
def contar_stock(modo):
    """modo = 'contar' (lo que hay de verdad) o 'compra' (lo que llegó)."""
    if modo not in ("contar", "compra"):
        abort(404)
    lista = lista_de_stock()
    if request.method == "POST":
        db = obtener_db()
        ahora = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        resultado = []
        for i in lista:
            cantidad = numero_decimal(f"insumo_{i['id']}")
            if cantidad is None or cantidad < 0:
                continue
            if modo == "contar":
                promedio_antes = i.get("rinde")
                db.execute("""INSERT INTO movimientos_stock (insumo_id, fecha, tipo, envases, esperado)
                              VALUES (?, ?, 'conteo', ?, ?)""", (i["id"], ahora, cantidad, i["hay"]))
                fila = {**i, "contado": cantidad,
                        "diferencia": cantidad - i["hay"] if i["hay"] is not None else 0}
                if i["tipo"] == "botella":
                    # En las botellas no hay "faltan": se mira cuánto rindió cada una
                    periodos = rindes_de(i["id"])
                    fila["periodo"] = periodos[-1] if periodos else None
                    fila["promedio"] = promedio_antes
                    rinde = fila["periodo"]["rinde"] if fila["periodo"] else None
                    fila["rinde_bajo"] = bool(rinde and promedio_antes and rinde < promedio_antes * 0.75)
                    fila["diferencia"] = 0
                resultado.append(fila)
            elif cantidad > 0:
                db.execute("""INSERT INTO movimientos_stock (insumo_id, fecha, tipo, envases)
                              VALUES (?, ?, 'compra', ?)""", (i["id"], ahora, cantidad))
                resultado.append({**i, "llego": cantidad})
        db.commit()
        if not resultado:
            flash("No escribiste ninguna cantidad.", "error")
            return redirect(url_for("contar_stock", modo=modo))
        if modo == "compra":
            flash(f"📥 Compra cargada: {len(resultado)} producto(s).", "ok")
            return redirect(url_for("stock"))
        # Del conteo, primero lo que FALTA y las botellas que rindieron poco
        resultado.sort(key=lambda r: (not r.get("rinde_bajo"), r["diferencia"]))
        return render_template("stock_resultado.html", resultado=resultado)
    sugerido, sugerido_visible = {}, {}
    if modo == "compra":
        sugerido = {x["id"]: x["comprar"] for x in lista_para_comprar()}
        if request.args.get("lista") == "1":       # vino de "Ya compré: cargar esta lista"
            sugerido_visible = sugerido
        # Arriba lo que se está acabando (lo que más se compra), después el resto
        lista.sort(key=lambda i: (i["id"] not in sugerido, not i["bajo"], i["nombre"]))
    return render_template("stock_contar.html", lista=lista, modo=modo,
                           sugerido=sugerido, sugerido_visible=sugerido_visible)


@app.route("/stock/insumo/nuevo", methods=["GET", "POST"])
@app.route("/stock/insumo/<int:insumo_id>", methods=["GET", "POST"])
def editar_insumo(insumo_id=None):
    db = obtener_db()
    insumo = db.execute("SELECT * FROM insumos WHERE id = ?", (insumo_id,)).fetchone() if insumo_id else None
    if insumo_id and insumo is None:
        abort(404)
    if request.method == "POST":
        if request.form.get("accion") == "ajuste" and insumo:
            cantidad = numero_decimal("ajuste_cantidad")
            motivo = request.form.get("ajuste_motivo", "Otro")
            if not cantidad:
                flash("Poné cuánto (ej: 1 o 0,5).", "error")
            else:
                signo = 1 if motivo == "Se encontró / sobró" else -1
                db.execute("""INSERT INTO movimientos_stock (insumo_id, fecha, tipo, envases, nota)
                              VALUES (?, datetime('now', 'localtime'), 'ajuste', ?, ?)""",
                           (insumo_id, signo * abs(cantidad), motivo))
                if motivo == MOTIVO_COPAS:
                    # La botella pasa al vino para copas (Lainé, o La Linda si no hay)
                    copas = insumo_de_copas()
                    if copas and copas["id"] != insumo_id:
                        db.execute("""INSERT INTO movimientos_stock (insumo_id, fecha, tipo, envases, nota)
                                      VALUES (?, datetime('now', 'localtime'), 'compra', ?, ?)""",
                                   (copas["id"], abs(cantidad), f"Abierta: {insumo['nombre']}"))
                db.commit()
                flash(f"✏️ {insumo['nombre']}: {'+' if signo > 0 else '−'}{formato_envases(abs(cantidad), insumo['tipo'])} ({motivo}).", "ok")
            return redirect(url_for("editar_insumo", insumo_id=insumo_id))
        if request.form.get("accion") == "baja" and insumo:
            db.execute("UPDATE insumos SET activo = 0 WHERE id = ?", (insumo_id,))
            db.commit()
            flash(f"{insumo['nombre']} ya no se controla.", "ok")
            return redirect(url_for("stock"))
        nombre = request.form.get("nombre", "").strip()
        tipo = "botella" if request.form.get("tipo") == "botella" else "unidad"
        porciones = 1          # las botellas ya no dicen cuántos tragos salen: el sistema lo aprende
        minimo = numero_decimal("minimo") or 0
        elegidos = request.form.getlist("producto_id", type=int)
        if not nombre:
            flash("Poné el nombre.", "error")
            return redirect(request.url)
        if insumo:
            db.execute("UPDATE insumos SET nombre = ?, tipo = ?, porciones = ?, minimo = ? WHERE id = ?",
                       (nombre, tipo, porciones, minimo, insumo_id))
        else:
            insumo_id = db.execute("INSERT INTO insumos (nombre, tipo, porciones, minimo) VALUES (?, ?, ?, ?)",
                                   (nombre, tipo, porciones, minimo)).lastrowid
        db.execute("DELETE FROM insumo_productos WHERE insumo_id = ?", (insumo_id,))
        for producto_id in elegidos:
            # "1" = un trago/copa, "2" = doble, "entera" = se vende la botella entera (un vino)
            uso = request.form.get(f"uso_{producto_id}", "1")
            entera = 1 if (uso == "entera" or tipo == "unidad") else 0
            usa = 1 if entera else (2 if uso == "2" else 1)
            db.execute("INSERT INTO insumo_productos (insumo_id, producto_id, porciones, entera) VALUES (?, ?, ?, ?)",
                       (insumo_id, producto_id, usa, entera))
        db.commit()
        flash(f"✔ {nombre} guardado ({len(elegidos)} producto(s) de la carta lo descuentan).", "ok")
        return redirect(url_for("stock"))

    unidos = {}
    if insumo:
        unidos = {f["producto_id"]: ("entera" if f["entera"] else str(int(f["porciones"]))) for f in
                  db.execute("SELECT producto_id, porciones, entera FROM insumo_productos WHERE insumo_id = ?",
                             (insumo_id,))}
    carta = carta_por_categoria()
    movimientos = db.execute("""
        SELECT * FROM movimientos_stock WHERE insumo_id = ? ORDER BY fecha DESC, id DESC LIMIT 15
    """, (insumo_id,)).fetchall() if insumo else []
    periodos = list(reversed(rindes_de(insumo_id)))[:8] if insumo and insumo["tipo"] == "botella" else []
    copas = insumo_de_copas()
    es_vino = insumo and insumo["tipo"] == "unidad" and db.execute("""
        SELECT 1 FROM insumo_productos JOIN productos ON productos.id = insumo_productos.producto_id
        JOIN categorias ON categorias.id = productos.categoria_id
        WHERE insumo_productos.insumo_id = ? AND categorias.nombre LIKE 'Vino%'
    """, (insumo_id,)).fetchone() is not None
    return render_template("stock_insumo.html", insumo=insumo, unidos=unidos, carta=carta,
                           motivo_copas=MOTIVO_COPAS if (es_vino and copas) else None,
                           copas=copas,
                           movimientos=movimientos, hay=stock_de(insumo) if insumo else None,
                           periodos=periodos, promedio=rinde_promedio(rindes_de(insumo_id)) if insumo else None)


# Botellas sugeridas a partir de la carta: botella -> tragos que salen de ella.
# Es un punto de partida: después cada uno se corrige en su ficha (✏️) si en el bar se hace distinto.
BOTELLAS_SUGERIDAS = {
    "Fernet Branca": ["Fernet Branca", "Fernet Branca con coca"],
    "Branca Menta": ["Fernet Branca Menta"],
    "Gin Beefeater": ["Gin tonic Beefeater", "Martini Dry con gin"],
    "Gin Tanqueray": ["Gin tonic Tanqueray"],
    "Gin Bombay": ["Gin tonic Bombay"],
    "Ginebra Llave": ["Gin tonic Ginebra Llave"],
    "Campari": ["Campari", "Negroni"],
    "Aperol": ["Aperol", "Aperol Spritz"],
    "Cynar": ["Cynar julep"],
    "Martini Rosso": ["Martini Rosso", "Negroni"],
    "Martini Bianco": ["Martini Bianco"],
    "Cinzano Rosso": ["Cinzano Rosso"],
    "Gancia": ["Gancia batido con limón"],
    "Bailey's": ["Bailey's"],
    "Amarula": ["Amarula"],
    "Tía María": ["Tía María"],
    "Caña Legui": ["Caña Legui"],
    "Coñac Reserva San Juan": ["Coñac Reserva San Juan"],
    "Malibu": ["Mojito Malibu"],
    "Havana Club 3 años": ["Ron Havana Club 3 años", "Mojito cubano", "Cuba libre"],
    "Havana Club Añejo Especial": ["Ron Havana Club Añejo Especial"],
    "Havana Club 7 años": ["Ron Havana Club 7 años"],
    "Bacardi": ["Ron Bacardi"],
    "Piña colada (ya hecha)": ["Piña colada"],
    "Tequila José Cuervo": ["Tequila José Cuervo", "Tequila Sunrise"],
    "Smirnoff": ["Vodka Smirnoff", "Vodka Smirnoff con naranja"],
    "Absolut": ["Vodka Absolut"],
    "Absolut saborizado": ["Vodka Absolut saborizado"],
    "Johnnie Walker Red Label": ["Whisky Johnnie Walker Red Label"],
    "Johnnie Walker Black Label": ["Whisky Johnnie Walker Black Label"],
    "Jameson": ["Whisky Jameson"],
    "Jack Daniel's": ["Whisky Jack Daniel's"],
    "Jim Beam": ["Whisky Jim Beam"],
    "Vino para copas": ["Copa de vino Malbec"],
}


@app.route("/stock/armar-botellas", methods=["POST"])
def armar_botellas():
    """Un toque: crea las botellas de la barra con sus tragos (las que todavía no existan)."""
    db = obtener_db()
    existentes = {f["nombre"] for f in db.execute("SELECT nombre FROM insumos WHERE activo = 1")}
    activos = {f["nombre"]: f["id"] for f in db.execute("SELECT id, nombre FROM productos WHERE activo = 1")}
    creadas = 0
    for botella, tragos in BOTELLAS_SUGERIDAS.items():
        ids = [activos[t] for t in tragos if t in activos]
        if botella in existentes or not ids:
            continue
        nueva = db.execute("INSERT INTO insumos (nombre, tipo, porciones, minimo) VALUES (?, 'botella', 1, 1)",
                           (botella,)).lastrowid
        for producto_id in ids:
            db.execute("INSERT INTO insumo_productos (insumo_id, producto_id, porciones, entera) VALUES (?, ?, 1, 0)",
                       (nueva, producto_id))
        creadas += 1
    # Tragos que quedaron sin ninguna botella (para que se vea qué falta unir)
    sueltos = [f["nombre"] for f in db.execute(f"""
        SELECT productos.nombre FROM productos
        JOIN categorias ON categorias.id = productos.categoria_id
        WHERE productos.activo = 1 AND categorias.nombre IN ({",".join("?" * len(CATEGORIAS_DE_BARRA))})
          AND productos.id NOT IN (SELECT producto_id FROM insumo_productos
                                   JOIN insumos ON insumos.id = insumo_productos.insumo_id WHERE insumos.activo = 1)
    """, CATEGORIAS_DE_BARRA)]
    db.commit()
    flash(f"✔ {creadas} botella(s) armadas con sus tragos. Revisalas y hacé el primer 📋 conteo." if creadas
          else "Las botellas ya estaban armadas.", "ok")
    if sueltos:
        flash("Tragos sin botella (unilos a mano si hace falta): " + ", ".join(sueltos), "error")
    return redirect(url_for("stock"))


@app.route("/stock/armar", methods=["POST"])
def armar_stock_por_unidad():
    """Un toque: crea el control de todo lo que se vende por unidad (cervezas, gaseosas, vinos)."""
    db = obtener_db()
    productos = db.execute(f"""
        SELECT productos.id, productos.nombre FROM productos
        JOIN categorias ON categorias.id = productos.categoria_id
        WHERE productos.activo = 1
          AND categorias.nombre IN ({",".join("?" * len(CATEGORIAS_POR_UNIDAD))})
          AND productos.id NOT IN (SELECT producto_id FROM insumo_productos)
    """, CATEGORIAS_POR_UNIDAD).fetchall()
    creados = 0
    for p in productos:
        if any(p["nombre"].startswith(h) for h in HECHOS_EN_EL_BAR):
            continue
        nuevo = db.execute("INSERT INTO insumos (nombre, tipo, porciones, minimo) VALUES (?, 'unidad', 1, 0)",
                           (p["nombre"],)).lastrowid
        db.execute("INSERT INTO insumo_productos (insumo_id, producto_id, porciones, entera) VALUES (?, ?, 1, 1)",
                   (nuevo, p["id"]))
        creados += 1
    db.commit()
    flash(f"✔ {creados} producto(s) por unidad listos para controlar. Ahora hacé el primer 📋 conteo." if creados
          else "Ya estaba todo armado.", "ok")
    return redirect(url_for("stock"))


# =====================================================================
# CARTA: cambiar precios, agregar y sacar productos.
# Solo con la jornada CERRADA (antes o después del turno), para que no cambie
# un precio en medio de la noche. Las cuentas viejas no se tocan: cada renglón
# guardó su precio del momento (precio_unitario).
# =====================================================================
def redondear_a_cien(monto):
    return int(round(monto / 100.0)) * 100


@app.route("/carta", methods=["GET", "POST"])
def editar_carta():
    db = obtener_db()
    turno = turno_abierto()
    if request.method == "POST":
        if turno:
            flash("🔒 Con la jornada abierta no se pueden cambiar los precios. Hacelo antes o después del turno.", "error")
            return redirect(url_for("editar_carta"))
        accion = request.form.get("accion")
        producto_id = request.form.get("producto_id", type=int)

        if accion == "guardar":
            nombre = request.form.get("nombre", "").strip()
            precio = numero_del_formulario("precio")
            va_a_barra = 1 if request.form.get("va_a_barra") else 0
            anterior = db.execute("SELECT nombre, CAST(precio AS INTEGER) AS precio FROM productos WHERE id = ?",
                                  (producto_id,)).fetchone()
            if not nombre or precio is None or precio <= 0:
                flash("Revisá el nombre y el precio.", "error")
            elif anterior and nombre != anterior["nombre"] and opciones_de(anterior["nombre"]) != opciones_de(nombre):
                # Las opciones (frutas del gin, completo/simple del crudo...) van por el nombre:
                # renombrarlo las haría desaparecer.
                flash(f"«{anterior['nombre']}» tiene opciones que dependen del nombre: el nombre no se puede cambiar "
                      "desde acá (el precio sí).", "error")
            else:
                db.execute("UPDATE productos SET nombre = ?, precio = ?, va_a_barra = ? WHERE id = ?",
                           (nombre, precio, va_a_barra, producto_id))
                db.commit()
                if anterior and anterior["precio"] != precio:
                    flash(f"✔ {nombre}: {formato_plata(anterior['precio'])} → {formato_plata(precio)}", "ok")
                else:
                    flash(f"✔ {nombre} guardado.", "ok")

        elif accion == "alternar":
            db.execute("UPDATE productos SET activo = 1 - activo WHERE id = ?", (producto_id,))
            db.commit()
            fila = db.execute("SELECT nombre, activo FROM productos WHERE id = ?", (producto_id,)).fetchone()
            flash(f"{fila['nombre']}: " + ("vuelve a la carta." if fila["activo"] else "sacado de la carta (no se borra)."), "ok")

        elif accion == "agregar":
            nombre = request.form.get("nombre", "").strip()
            precio = numero_del_formulario("precio")
            categoria_id = request.form.get("categoria_id", type=int)
            subcategoria = request.form.get("subcategoria") or None
            existe = db.execute("SELECT 1 FROM productos WHERE nombre = ? AND categoria_id = ?",
                                (nombre, categoria_id)).fetchone()
            if not nombre or precio is None or precio <= 0 or not categoria_id:
                flash("Para agregar: nombre, precio y categoría.", "error")
            elif existe:
                flash(f"Ya existe «{nombre}» en esa categoría.", "error")
            else:
                db.execute("""INSERT INTO productos (nombre, precio, categoria_id, activo, subcategoria, va_a_barra)
                              VALUES (?, ?, ?, 1, ?, ?)""",
                           (nombre, precio, categoria_id, subcategoria, 1 if request.form.get("va_a_barra") else 0))
                agrupar_vinos_como_la_carta(db)       # si es un vino, va a su grupo solo
                db.commit()
                flash(f"✔ {nombre} agregado a la carta: {formato_plata(precio)}", "ok")

        elif accion == "aumento":
            # Subir (o bajar) toda una categoría un %, redondeado a $100
            categoria_id = request.form.get("categoria_id", type=int)
            try:
                porcentaje = float(request.form.get("porcentaje", "").replace(",", "."))
            except ValueError:
                porcentaje = 0
            if not porcentaje or not -50 <= porcentaje <= 200:
                flash("Poné un porcentaje entre -50 y 200.", "error")
            else:
                productos = db.execute("SELECT id, precio FROM productos WHERE categoria_id = ? AND activo = 1",
                                       (categoria_id,)).fetchall()
                db.executemany("UPDATE productos SET precio = ? WHERE id = ?",
                               [(redondear_a_cien(p["precio"] * (1 + porcentaje / 100)), p["id"]) for p in productos])
                db.commit()
                cat = db.execute("SELECT nombre FROM categorias WHERE id = ?", (categoria_id,)).fetchone()
                flash(f"✔ {cat['nombre']}: {len(productos)} precios {'subidos' if porcentaje > 0 else 'bajados'} "
                      f"{abs(porcentaje):g}% (redondeados a $100).", "ok")
        return redirect(url_for("editar_carta") + (f"#cat-{request.form.get('categoria_ancla')}"
                                                   if request.form.get("categoria_ancla") else ""))

    categorias = db.execute("SELECT id, nombre FROM categorias ORDER BY id").fetchall()
    productos = db.execute("""
        SELECT id, nombre, CAST(precio AS INTEGER) AS precio, categoria_id, activo, subcategoria, va_a_barra
        FROM productos ORDER BY activo DESC, nombre
    """).fetchall()
    por_categoria = {c["id"]: [] for c in categorias}
    for p in productos:
        por_categoria.setdefault(p["categoria_id"], []).append(p)
    return render_template("carta.html", categorias=categorias, por_categoria=por_categoria,
                           categorias_de_barra=CATEGORIAS_DE_BARRA,
                           bloqueada=turno is not None, subcategorias_tragos=list(SUBCATEGORIAS_TRAGOS))


@app.route("/copias", methods=["GET", "POST"])
def copias():
    if request.method == "POST":
        nombre = hacer_copia("manual")
        flash(f"💾 Copia hecha: {nombre}", "ok")
        return redirect(url_for("copias"))
    return render_template("copias.html", copias=listar_copias(), motivos=MOTIVOS,
                           carpeta=CARPETA_COPIAS, cuantas=COPIAS_A_GUARDAR)


@app.route("/copias/<nombre>")
def descargar_copia(nombre):
    if not (nombre.startswith("bar_") and nombre.endswith(".db")):
        abort(404)
    return send_from_directory(CARPETA_COPIAS, nombre, as_attachment=True)


@app.route("/cierre/<int:turno_id>")
def ver_cierre(turno_id):
    """Un cierre ya hecho, para revisarlo (solo lectura)."""
    db = obtener_db()
    turno = db.execute("SELECT * FROM turnos WHERE id = ?", (turno_id,)).fetchone()
    guardado = db.execute("SELECT * FROM cierres WHERE turno_id = ?", (turno_id,)).fetchone()
    if turno is None or guardado is None:
        abort(404)
    return render_template("cierre.html", turno=turno, d=calcular_cierre(turno_id),
                           r=revision_cierre(turno_id), contado=guardado["efectivo_total"],
                           observaciones=guardado["observaciones"], anteriores=turnos_cerrados())


# Opciones por producto: lo que antes se anotaba a mano en la comanda.
# La clave es el nombre exacto del producto, o el principio del nombre si termina en "*".
OPCIONES_PRODUCTOS = {
    # "varias": True -> se pueden elegir varias a la vez (el gin puede llevar pepino Y pomelo)
    "Gin tonic*": {"pregunta": "¿Con qué fruta? (podés elegir varias)",
                   "opciones": ["Pepino", "Pomelo", "Naranja", "Limón"], "varias": True},
    "Sándwich de jamón crudo": {"pregunta": "¿Completo o simple?",
                                "opciones": ["Completo (tomate y mayonesa)", "Simple (con manteca)"]},
    "Aperol": {"pregunta": "¿Con qué?", "opciones": ["Con soda", "Con jugo de naranja"]},
    "Lugarcito": {"pregunta": "¿Cómo sale?", "opciones": ["En pan", "Al plato"]},
}


def opciones_de(nombre_producto):
    """Las opciones de un producto, o None si no tiene."""
    for clave, datos in OPCIONES_PRODUCTOS.items():
        if clave == nombre_producto or (clave.endswith("*") and nombre_producto.startswith(clave[:-1])):
            return datos
    return None


app.jinja_env.globals["opciones_de"] = opciones_de


# Tragos separados por tipo. El orden de acá es el orden de los botones en la mesa.
SUBCATEGORIAS_TRAGOS = {
    "Gin": ["Gin tonic Beefeater", "Gin tonic Bombay", "Gin tonic Ginebra Llave", "Gin tonic Tanqueray", "Martini Dry con gin"],
    "Fernet": ["Fernet Branca", "Fernet Branca Menta", "Fernet Branca con coca"],
    "Whisky": ["Whisky Jack Daniel's", "Whisky Jameson", "Whisky Jim Beam", "Whisky Johnnie Walker Black Label", "Whisky Johnnie Walker Red Label"],
    "Ron": ["Ron Bacardi", "Ron Havana Club 3 años", "Ron Havana Club 7 años", "Ron Havana Club Añejo Especial", "Cuba libre", "Mojito cubano", "Mojito Malibu", "Piña colada"],
    "Vodka": ["Vodka Absolut", "Vodka Absolut saborizado", "Vodka Smirnoff", "Vodka Smirnoff con naranja"],
    "Tequila": ["Tequila José Cuervo", "Tequila Sunrise"],
    "Vermut": ["Martini Bianco", "Martini Rosso", "Cinzano Rosso", "Gancia batido con limón"],
    "Aperitivos": ["Aperol", "Aperol Spritz", "Campari", "Negroni", "Cynar julep"],
    "Licores": ["Amarula", "Bailey's", "Tía María", "Caña Legui", "Coñac Reserva San Juan"],
}


# Vinos agrupados TAL CUAL LA CARTA (mismos títulos y mismo orden que el papel),
# así el mozo los busca igual que siempre. Comienzo del nombre del producto -> título.
# Lo que en la carta va suelto, sin título (Familia Gascón, la copa, Lainé), va a "Otros".
# Los espumantes en la carta no tienen títulos: se muestran todos juntos, sin grupos.
VINOS_DE_LA_CARTA = {
    "Vinos tintos": {
        "D.V. Catena": "D.V. Catena (Catena Zapata)",
        "Rutini Colección": "Rutini Colección",
        "Luigi Bosca": "Luigi Bosca",
        "Salentein": "Salentein",
        "La Linda": "La Linda",
        "Escorihuela Gascón Roble": "Escorihuela Gascón Roble",
        "Familia Gascón": "Otros",
        "Copa de vino": "Otros",
        "Lainé": "Otros",
    },
    "Vinos blancos": {
        "Santa Julia": "Santa Julia",
        "Cafayate": "Cafayate",
        "Escorihuela Gascón": "Escorihuela Gascón",
    },
}
# Orden de los botones = orden en que aparecen arriba
ORDEN_VINOS = list(dict.fromkeys(t for grupos in VINOS_DE_LA_CARTA.values() for t in grupos.values()))


def grupo_de_vino(categoria, nombre):
    grupos = VINOS_DE_LA_CARTA.get(categoria)
    if grupos is None:
        return None                      # espumantes: sin grupos, como en la carta
    for comienzo, titulo in grupos.items():
        if nombre.startswith(comienzo):
            return titulo
    return nombre.split()[0]             # un vino nuevo que no está en la carta: por su marca


def agrupar_vinos_como_la_carta(conexion):
    """Pone a cada vino el título de la carta. Se hace siempre al arrancar,
    así si cambia la carta (o se carga un vino nuevo) alcanza con tocar VINOS_DE_LA_CARTA."""
    vinos = conexion.execute("""
        SELECT productos.id, productos.nombre, categorias.nombre FROM productos
        JOIN categorias ON categorias.id = productos.categoria_id
        WHERE categorias.nombre LIKE 'Vino%'
    """).fetchall()
    conexion.executemany("UPDATE productos SET subcategoria = ? WHERE id = ?",
                         [(grupo_de_vino(cat, nombre), id_) for id_, nombre, cat in vinos])


def version_de(archivo):
    """Un número que cambia cada vez que se modifica el archivo. Se agrega al link del CSS
    (estilo.css?v=...) para que el celular no se quede con una copia vieja guardada."""
    try:
        return int(os.path.getmtime(os.path.join(app.static_folder, archivo)))
    except OSError:
        return 0


app.jinja_env.globals["version_de"] = version_de


# Tablas que se fueron agregando con las mejoras (si faltan, se crean).
TABLAS_NUEVAS = [
    """CREATE TABLE IF NOT EXISTS equipos (
        id INTEGER PRIMARY KEY AUTOINCREMENT, fecha TEXT NOT NULL, empleado_id INTEGER NOT NULL,
        FOREIGN KEY (empleado_id) REFERENCES empleados(id), UNIQUE (fecha, empleado_id))""",
    """CREATE TABLE IF NOT EXISTS cambios_mesa (
        id INTEGER PRIMARY KEY AUTOINCREMENT, pedido_id INTEGER NOT NULL, mesa_anterior_id INTEGER,
        mesa_nueva_id INTEGER NOT NULL, hora TEXT NOT NULL,
        FOREIGN KEY (pedido_id) REFERENCES pedidos(id), FOREIGN KEY (mesa_anterior_id) REFERENCES mesas(id),
        FOREIGN KEY (mesa_nueva_id) REFERENCES mesas(id))""",
    """CREATE TABLE IF NOT EXISTS repartos_propina (
        turno_id INTEGER PRIMARY KEY, personas INTEGER NOT NULL, por_persona INTEGER NOT NULL,
        FOREIGN KEY (turno_id) REFERENCES turnos(id))""",
    """CREATE TABLE IF NOT EXISTS mesas_extra (
        id INTEGER PRIMARY KEY AUTOINCREMENT, pedido_id INTEGER NOT NULL, mesa_id INTEGER NOT NULL,
        FOREIGN KEY (pedido_id) REFERENCES pedidos(id), FOREIGN KEY (mesa_id) REFERENCES mesas(id),
        UNIQUE (pedido_id, mesa_id))""",
    """CREATE TABLE IF NOT EXISTS administradores (
        id INTEGER PRIMARY KEY AUTOINCREMENT, nombre TEXT NOT NULL, clave_hash TEXT NOT NULL,
        activo INTEGER NOT NULL DEFAULT 1)""",
    """CREATE TABLE IF NOT EXISTS insumos (
        id INTEGER PRIMARY KEY AUTOINCREMENT, nombre TEXT NOT NULL,
        tipo TEXT NOT NULL DEFAULT 'unidad',      -- 'unidad' o 'botella'
        porciones INTEGER NOT NULL DEFAULT 1, minimo REAL NOT NULL DEFAULT 0,
        activo INTEGER NOT NULL DEFAULT 1)""",
    """CREATE TABLE IF NOT EXISTS insumo_productos (
        insumo_id INTEGER NOT NULL REFERENCES insumos(id), producto_id INTEGER NOT NULL REFERENCES productos(id),
        porciones REAL NOT NULL DEFAULT 1,        -- tragos que usa (un doble = 2)
        PRIMARY KEY (insumo_id, producto_id))""",
    """CREATE TABLE IF NOT EXISTS movimientos_stock (
        id INTEGER PRIMARY KEY AUTOINCREMENT, insumo_id INTEGER NOT NULL REFERENCES insumos(id),
        fecha TEXT NOT NULL, tipo TEXT NOT NULL,  -- 'conteo', 'compra' o 'ajuste'
        envases REAL NOT NULL, esperado REAL)""",
]

# Columnas que se fueron agregando, EN ORDEN, cada una con lo que hay que completar
# la primera vez (los mismos pasos que mejoras.sql). Todas se agregan ANTES de cualquier
# UPDATE que las use: así una base vieja (o la de SISTEMA-BAR) se pone al día sin romperse.
COLUMNAS_NUEVAS = [
    ("formas_pago", "recargo_pct", "INTEGER NOT NULL DEFAULT 0",
     ["UPDATE formas_pago SET recargo_pct = 10 WHERE nombre = 'Credito'"]),
    ("pagos", "recargo", "INTEGER NOT NULL DEFAULT 0", []),
    ("categorias", "va_a_cocina", "INTEGER NOT NULL DEFAULT 0",
     ["UPDATE categorias SET va_a_cocina = 1 WHERE nombre IN ('Sándwiches', 'Panqueques', 'Empanadas', 'Pizzas')"]),
    ("detalle_pedido", "pedido_en", "TEXT",
     ["UPDATE detalle_pedido SET pedido_en = (SELECT hora FROM pedidos WHERE pedidos.id = detalle_pedido.pedido_id)"]),
    ("detalle_pedido", "listo_en", "TEXT",
     ["UPDATE detalle_pedido SET listo_en = COALESCE(pedido_en, datetime('now', 'localtime'))"]),
    ("detalle_pedido", "aviso_visto", "INTEGER NOT NULL DEFAULT 0",
     ["UPDATE detalle_pedido SET aviso_visto = 1"]),
    ("productos", "subcategoria", "TEXT", []),      # se completa abajo (tragos y vinos)
    ("propinas", "pago_id", "INTEGER REFERENCES pagos(id)", []),
    ("pedidos", "personas", "INTEGER", []),
    ("pagos", "hora", "TEXT", []),
    ("detalle_pedido", "nota", "TEXT",
     ["UPDATE productos SET activo = 0 WHERE nombre = 'Sándwich de jamón crudo completo'"]),
    # Comandas: lo que ya existía se toma como enviado a la hora en que se pidió.
    ("detalle_pedido", "enviado_en", "TEXT",
     ["UPDATE detalle_pedido SET enviado_en = COALESCE(pedido_en, datetime('now', 'localtime'))"]),
    ("empleados", "pin_hash", "TEXT", []),
    ("detalle_pedido", "cargado_por", "TEXT", []),
    # 1 = el producto vende la botella/unidad entera (exacto); 0 = sale un trago o una copa
    ("insumo_productos", "entera", "INTEGER NOT NULL DEFAULT 0",
     ["UPDATE insumo_productos SET entera = 1 WHERE insumo_id IN (SELECT id FROM insumos WHERE tipo = 'unidad')"]),
    ("movimientos_stock", "nota", "TEXT", []),
    ("consumos_personal", "hora", "TEXT",
     ["UPDATE consumos_personal SET hora = (SELECT turnos.fecha || ' ' || turnos.hora_inicio || ':00' "
      "FROM turno_empleados JOIN turnos ON turnos.id = turno_empleados.turno_id "
      "WHERE turno_empleados.id = consumos_personal.turno_empleados_id)"]),
    # Qué prepara la barra: se marca UNA vez (después se cambia desde 🍽️ Carta)
    ("productos", "va_a_barra", "INTEGER NOT NULL DEFAULT 0",
     ["UPDATE productos SET va_a_barra = 1 WHERE nombre IN ('Limonada', 'Pomelada', 'Jugo de naranja') "
      "OR categoria_id IN (SELECT id FROM categorias WHERE nombre = 'Tragos')"]),
    ("productos", "es_copa_de_vino", "INTEGER NOT NULL DEFAULT 0",
     ["UPDATE productos SET es_copa_de_vino = 1 WHERE nombre LIKE 'Copa de vino%'"]),
    ("pedidos", "descuento_pct", "INTEGER", []),
    ("pagos_sueldo", "liquidado_en_cero", "INTEGER NOT NULL DEFAULT 0", []),
]

TABLAS_DE_SISTEMA_BAR = ["categorias", "productos", "mesas", "empleados", "turnos", "pedidos",
                         "detalle_pedido", "pagos", "formas_pago", "propinas", "gastos"]


class BaseIncompleta(Exception):
    pass


def columnas_de(conexion, tabla):
    return {fila[1] for fila in conexion.execute(f"PRAGMA table_info({tabla})")}


def asegurar_estructura():
    """Pone al día una base de una versión anterior (o la de SISTEMA-BAR).
    Todo junto o nada: si algo falla en el medio, la base queda como estaba."""
    if not Path(RUTA_BASE).exists():
        raise BaseIncompleta("No existe bar.db en la carpeta del sistema.")
    conexion = sqlite3.connect(Path(RUTA_BASE).resolve().as_uri() + "?mode=rw", uri=True, isolation_level=None)
    try:
        existentes = {f[0] for f in conexion.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
        faltan = [t for t in TABLAS_DE_SISTEMA_BAR if t not in existentes]
        if faltan:
            raise BaseIncompleta("A bar.db le faltan tablas básicas: " + ", ".join(faltan))
        conexion.execute("BEGIN")
        for crear in TABLAS_NUEVAS:
            conexion.execute(crear)
        for tabla, columna, definicion, despues in COLUMNAS_NUEVAS:
            if columna not in columnas_de(conexion, tabla):
                conexion.execute(f"ALTER TABLE {tabla} ADD COLUMN {columna} {definicion}")
                for sql in despues:
                    conexion.execute(sql)

        # --- Desde acá, todas las columnas existen: recién ahora se completan datos ---
        # Tragos por tipo (solo los que no tienen grupo todavía)
        for grupo, nombres in SUBCATEGORIAS_TRAGOS.items():
            conexion.executemany("UPDATE productos SET subcategoria = ? WHERE nombre = ? AND subcategoria IS NULL",
                                 [(grupo, nombre) for nombre in nombres])
        agrupar_vinos_como_la_carta(conexion)
        # Lo que quedó pendiente "en la barra" de cuando todas las bebidas iban ahí, se da por servido
        conexion.execute(f"""
            UPDATE detalle_pedido SET listo_en = COALESCE(enviado_en, pedido_en), aviso_visto = 1
            WHERE listo_en IS NULL AND enviado_en IS NOT NULL
              AND producto_id IN (SELECT productos.id FROM productos
                                  JOIN categorias ON categorias.id = productos.categoria_id
                                  WHERE {DESTINO} = 'mozo')
        """)
        # El puesto "CAJERO" pasó a llamarse "ENCARGADO/CAJERO"; "Redondeo propina" ya no es un gasto
        conexion.execute("UPDATE empleados SET puesto = 'ENCARGADO/CAJERO' WHERE puesto = 'CAJERO'")
        conexion.execute("COMMIT")
    except Exception:
        if conexion.in_transaction:
            conexion.execute("ROLLBACK")
        raise
    finally:
        conexion.close()


def arrancar_base():
    """Al prender: si la base no está o le falta algo básico, se avisa claro (y no se crea un archivo vacío)."""
    try:
        asegurar_estructura()
    except BaseIncompleta as error:
        print("\n  ======================================================")
        print(f"   ⚠️  {error}")
        print("   Para crear la base de prueba: doble clic en reiniciar_demo.bat")
        print("   Si tenías datos, recuperá la última copia de la carpeta 'copias'")
        print("   (ver README: 'Cómo recuperar una copia').")
        print("  ======================================================\n")
        raise SystemExit(1)


arrancar_base()   # corre una vez, cada vez que arranca la app


# ---------------------------------------------------------------
# CONECTAR UN CELULAR O TABLET (mismo Wi-Fi)
# ---------------------------------------------------------------

PUERTO = 5000


def ip_en_el_wifi():
    """La dirección de esta compu dentro del Wi-Fi (ej: 192.168.0.15).
    Truco: se "apunta" a una dirección de afuera sin mandar nada, y se mira por dónde saldría."""
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.connect(("8.8.8.8", 80))
            return s.getsockname()[0]
    except OSError:
        return None


def qr_svg(texto):
    """Código QR en SVG, si la librería qrcode está instalada (iniciar.bat la instala).
    Si no está, devuelve None y la pantalla muestra solo la dirección escrita."""
    try:
        import qrcode
        import qrcode.image.svg
    except ImportError:
        return None
    try:
        imagen = qrcode.make(texto, image_factory=qrcode.image.svg.SvgPathImage, box_size=12, border=2)
        svg = imagen.to_string(encoding="unicode")
        return svg if isinstance(svg, str) else svg.decode("utf-8")
    except Exception:
        return None   # si algo falla con el QR, la pantalla muestra la dirección escrita


@app.route("/conectar")
def conectar():
    ip = ip_en_el_wifi()
    direccion = f"http://{ip}:{PUERTO}" if ip else None
    return render_template("conectar.html", direccion=direccion,
                           qr=qr_svg(direccion) if direccion else None)


@app.errorhandler(404)
def no_encontrado(error):
    return render_template("error.html", titulo="No se encontró",
                           mensaje="Esa página o esa cuenta no existe."), 404


@app.errorhandler(500)
def error_interno(error):
    # En vez de mostrar el código (lo que hace el modo de prueba), un aviso tranquilo.
    return render_template("error.html", titulo="Algo salió mal",
                           mensaje="No se pudo completar. Volvé al salón y probá de nuevo; "
                                   "lo que ya estaba guardado no se perdió."), 500


if __name__ == "__main__":
    # MODO NORMAL: se puede entrar desde el celular en el mismo Wi-Fi (host 0.0.0.0).
    # MODO PRUEBA (para programar): BAR_DEBUG=1 -> muestra los errores con detalle,
    # pero SOLO en esta compu (127.0.0.1). Nunca prender el modo prueba abierto al Wi-Fi:
    # desde la pantalla de error se podrían ejecutar comandos en la compu.
    if os.environ.get("BAR_DEBUG") == "1":
        app.run(debug=True, host="127.0.0.1", port=PUERTO)
    else:
        try:
            hacer_copia("inicio")
        except Exception as error:
            print(f"  ⚠️  No se pudo hacer la copia de seguridad: {error}")
        ip = ip_en_el_wifi()
        print("\n  ======================================================")
        print(f"   Bar Referencia prendido")
        print(f"   En esta compu:      http://localhost:{PUERTO}")
        if ip:
            print(f"   Celular / tablet:   http://{ip}:{PUERTO}  (mismo Wi-Fi)")
        print("   Para apagarlo, cerrá esta ventana.")
        print("  ======================================================\n")
        app.run(debug=False, host="0.0.0.0", port=PUERTO)

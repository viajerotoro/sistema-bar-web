# Sistema de gestión para bares y restaurantes (demo)

Aplicación web en **Python + Flask + SQLite** para manejar la noche de un bar desde el celular: salón, pedidos, comandas a cocina y barra, cobros, cierre de caja y stock.

Nació de un problema real: en un bar que trabaja en papel, las comandas se pierden, la caja no cuadra y el stock no se controla. Definí los requisitos a partir de esa operación diaria y desarrollé el sistema con asistencia de IA.

> Esta es una **versión de demostración**: todos los datos (personal, clientes y movimientos) son inventados.

## Capturas

| Salón | Pedido |
|---|---|
| ![Salón](capturas/salon.png) | ![Pedido](capturas/pedido.png) |

| Cocina | Desde el celular |
|---|---|
| ![Cocina](capturas/cocina.png) | <img src="capturas/salon_celular.png" width="260"> |

## Qué hace

- **Salón y pedidos:** mesas por sector, pedidos por mesa, mesas unidas y cuentas separadas.
- **Comandas:** el mozo envía la comanda y cocina y barra la reciben **por orden de llegada**, aunque haya varios mozos cargando a la vez.
- **Cobros y caja:** pagos divididos (efectivo, tarjeta, QR), descuentos, propinas, gastos y un **cierre de caja que señala las diferencias**.
- **Usuarios y permisos:** administradores con contraseña (guardada con hash) y personal con PIN de 4 dígitos; bloqueo ante muchos intentos fallidos.
- **Stock de bebidas:** descuenta lo vendido, calcula cuánto rinde cada botella y arma la lista de compras.
- **Copias de seguridad** automáticas y manuales.

## Tecnologías

Python 3.10+ · Flask · SQLite · Jinja2 · HTML · CSS · JavaScript

## Cómo probarla

```bash
pip install flask
python crear_base.py
python app.py
```

Abrir **http://localhost:5000**.

Usuarios de la demo:
- **Encargado** → contraseña `demo1234`
- **Personal** → PIN `1111`

Desde un celular en la misma red Wi-Fi: `http://IP-DE-LA-COMPU:5000`.

## Estructura

| Archivo | Qué tiene |
|---|---|
| `app.py` | Rutas de Flask y consultas SQL |
| `templates/` | HTML de cada pantalla (Jinja2) |
| `static/estilo.css` | Estilos |
| `schema.sql` · `mejoras.sql` | Estructura de la base de datos |
| `datos_prueba.sql` · `demo_noche_abierta.sql` | Datos inventados para la demo |
| `crear_base.py` | Crea `bar.db` con la demo |
| `README_DETALLE.md` | Documentación detallada de cada pantalla |

## Autor

Ramiro Noé Bär · Córdoba, Argentina

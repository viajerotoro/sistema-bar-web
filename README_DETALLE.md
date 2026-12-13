# Bar Referencia

App web tipo Fudo para manejar la noche de un bar: salón, pedidos, cobros, gastos y cierre de caja.
Es una **app de referencia** para construir `SISTEMA-BAR` con estilo propio.

Usa la misma base de datos que SISTEMA-BAR (`schema.sql` + `datos_prueba.sql`).

## Cómo prenderla

```
pip install flask
python crear_base.py
python app.py
```

Abrir **http://localhost:5000** en el navegador.
Desde el celular (en la misma red Wi-Fi): `http://IP-DE-LA-COMPU:5000`.

`crear_base.py` borra y vuelve a crear `bar.db` con una noche abierta de demostración.

## Pantallas

| Pantalla | URL | Qué hace |
|---|---|---|
| Salón | `/` | Mesas por sector, libres u ocupadas, total sin cobrar y minutos abiertas |
| Pedido | `/mesa/<id>` · `/pedido/<id>` | Carta con buscador y categorías; un toque agrega, `−` quita |
| Cobrar | `/pedido/<id>/cobrar` | Pagos divididos en cualquier forma, descuentos con motivo y cierre de la cuenta |
| Gastos | `/gastos` | Gastos del turno pagados con la caja |
| Cierre | `/cierre` | Ventas por forma de pago, recargos y efectivo esperado vs contado |
| Equipos | `/equipos` | Armado de la semana (jueves, viernes y sábado) y texto listo para WhatsApp |
| Personal | `/personal` | Alta y baja de empleados con puesto y pago por noche |
| Equipo de hoy | `/turno/equipo` | Cambios de último momento en el equipo del turno |
| Cocina | `/cocina` | Comandas de comida pendientes, con un botón grande **LISTO** por mesa |

## Archivos

| Archivo | Qué tiene |
|---|---|
| `app.py` | Toda la lógica: rutas de Flask y consultas SQL, comentadas |
| `templates/` | El HTML de cada pantalla (Jinja2) |
| `static/estilo.css` | Los estilos. Los colores están en variables al principio |
| `crear_base.py` | Crea `bar.db` desde los `.sql` |
| `mejoras.sql` | Columnas nuevas para el recargo de crédito y el aviso de comida lista |
| `demo_noche_abierta.sql` | Una noche abierta con mesas ocupadas, para ver la app con datos |

## Pedidos del equipo del bar

**Recargo de crédito (10%).** Se cobra solo sobre lo que se paga con crédito. Al elegir Crédito,
la app muestra cuánto pasar por el posnet (ej: cubre $20.000 → pasá $22.000). El recargo se guarda
aparte del pago y el cierre lo muestra en su propia línea; no toca el efectivo.

**Comida lista (reemplaza al láser 🔴).** La cocina ve las comandas y toca **LISTO** (un toque por mesa).
En la barra aparece una franja que titila con la mesa y el plato, **sin sonido** (suena la música).
Si el celular lo permite, vibra. El aviso se borra solo cuando alguien entra a esa mesa,
o a los 10 minutos: **nadie tiene que tocar "Entregado"**. Las bebidas no pasan por cocina.
Qué categorías van a la cocina se define en `categorias.va_a_cocina`.

**Equipos de la semana.** Los miércoles se tilda quién trabaja cada noche, agrupado como la nota
de siempre (Cocina / Mozos / Barra / Caja), y un botón copia el texto para el grupo del bar y el jefe.
Al abrir el turno, el equipo de ese día se carga solo; si alguien falta, se cambia en "Equipo de hoy".

## Ideas que aplica

- **Foto del precio:** al agregar un producto se guarda el precio de ese momento en `precio_unitario`.
- **Consultas con `?`:** nunca se arma SQL con f-strings (evita la inyección SQL).
- **POST → redirect:** después de guardar se redirige, así recargar la página no carga dos veces.
- **Transacción en el cierre:** el cierre y la hora de fin del turno se guardan juntos o no se guarda ninguno.

## Pendientes (anotado el 01/12/2026)

| Pendiente | Prioridad | Por qué |
|---|---|---|
| ✏️ ~~Notas en la comanda~~ | ✅ Hecho (01/12) | Opciones por producto (ventana al tocarlo) + nota libre con 📝; se ven en la cuenta y en la cocina |
| 🖨️ **Imprimir planilla** del turno con el **mismo formato de la planilla de papel** que se usa hoy (la de la noche del 16/07) | 🟡 Media | Para tenerla en papel como siempre y que el dueño la reconozca al toque |
| 📒 **Deuda del personal** | 🟡 Media | Si alguien consume más de lo que cobra, que la deuda pase sola al turno siguiente |
| 📦 **Control de stock** (barra) | ✅ Hecho 01/12 | Saber qué se está terminando y qué pedirle a cada proveedor |
| 💾 **Copias de seguridad** automáticas | ✅ Hecho 01/12 | Al abrir, al cerrar la caja, cada hora y antes de reiniciar la demo |
| 🔌 **Aguantar cortes de luz y de Wi-Fi** | 🟡 Media | El sistema tiene que seguir andando aunque se corte algo |
| 👤 **Usuarios y contraseñas** | ✅ Hecho 01/12 | Dueño, encargado de turno y desarrollador: todo. Mozos: solo salón, mesas y carta, en el horario del turno, sin ver personal, sueldos ni historial. Fuera del turno, solo entran los tres |
| 🏢 **Varios locales** | Para restaurantes | Pensado para la reunión con la dueña de restaurantes |
| 🍽️ **Modificadores en la carta** ("punto de la carne") | Para restaurantes | Junto con las notas en la comanda |
| 📅 **Reservas** | Para restaurantes | |

### Opciones por producto (para las notas en la comanda)

Lo que hoy se anota a mano en la comanda. El mozo lo elige con un toque y le llega escrito a la cocina o a la barra.

| Producto | Opciones |
|---|---|
| 🍸 **Gin tonic** (todos) | Fruta: **pepino**, **pomelo**, **naranja** o **limón** |
| 🥪 **Sándwich de jamón crudo** | **Completo**: jamón crudo, queso, tomate y mayonesa · **Simple**: jamón crudo, queso y manteca |
| 🍊 **Aperol** | Con **soda** o con **jugo de naranja** |
| 🥩 **Lugarcito** (sándwich de carne) | En **pan** o **al plato** |

Para revisar cuando se haga:
- El crudo hoy está cargado como **dos productos** ("Sándwich de jamón crudo" y "... completo", los dos a $13.800). Con opciones, quedaría **un solo producto** con "completo / simple".
- Además de las opciones fijas, dejar un campo de **nota libre** para lo que no esté previsto ("poco hielo", "sin aceitunas").

Antes del PDF de registro: hacer una **revisión crítica sincera** del sistema (buscar por qué podría fallar).

## 💾 Copias de seguridad

El sistema hace solo una copia completa de `bar.db` en la carpeta `copias`:
al abrirse, al cerrar la caja, cada hora mientras se trabaja y antes de `reiniciar_demo.bat`.
Se guardan las últimas 60. En el menú, **💾 Copias** muestra la lista, permite hacer una a mano y descargarla.

**Cómo recuperar una copia** (si la base se dañó o se borró algo):
1. Cerrá el sistema (la ventana negra).
2. Renombrá `bar.db` a `bar_dañada.db` (no la borres, por las dudas).
3. Copiá la copia que querés de la carpeta `copias` a la carpeta del sistema y renombrala `bar.db`.
4. Abrí `iniciar.bat`.

Cada tanto bajate una copia al celular o a un pendrive: si la compu se rompe, la carpeta `copias` se pierde con ella.

## 👤 Usuarios y permisos

- **Los que ven todo** (dueño, encargado, desarrollador): entran con **contraseña**, a cualquier hora.
  Se agregan en 🔑 Usuarios.
- **El personal** (mozos, bartenders, cocina): entra con un **PIN de 4 números**, solo mientras el turno
  está abierto. Ve salón, mesas, carta, cocina y barra. No cobra, no ve la plata del turno, sueldos,
  cierres ni horarios. Puede sacar lo que todavía no mandó; lo ya enviado lo saca el encargado.
  El PIN se pone en 👥 Personal → Editar.
- Al cerrar el turno, el personal queda afuera solo. 5 intentos mal = 2 minutos de espera.
- Cada producto guarda quién lo cargó, y la comanda de cocina/barra muestra quién la mandó.
- **Primera vez** (base sin usuarios): el sistema pide crear el primer usuario que ve todo.
- **Demo** (`reiniciar_demo.bat`): Encargado → `demo1234`; todo el personal → PIN `1111`.

## 🍽️ Carta y precios

Menú → 🍽️ Carta (solo el encargado). **Solo con la jornada cerrada**, antes o después del turno:
con el turno abierto se puede mirar pero no cambiar. Se puede cambiar nombre y precio, sacar un producto
de la carta (no se borra, se puede volver a poner), agregar productos nuevos (los vinos van solos a su
grupo; a los tragos se les elige el tipo) y subir toda una categoría un % (redondeado a $100).
Las cuentas viejas no cambian: cada renglón guardó el precio del momento.

## 📦 Stock de la barra

Menú → 📦 Stock (solo el encargado). La cocina no se controla.

- **Por unidad** (cervezas, gaseosas, vinos): exacto. Lo que se ENVÍA en una comanda se descuenta solo
  (si el encargado lo saca de la cuenta, vuelve). Al contar, dice "faltan 2". ⚡ arma todo de un toque.
- **Botellas** (fernet, gin, aperol...): como no se mide lo que se sirve, el sistema **aprende cuánto rinde**
  cada botella: botellas usadas entre dos conteos vs. tragos vendidos. Muestra el rinde de cada período y
  avisa si uno da más de 25% por debajo de lo normal. Con el rinde, estima cuánto queda (≈).
- **Copas de vino**: salen de "Vino para copas". Al abrir una Lainé (o una La Linda si no hay) para copas,
  en ese vino se carga el ajuste "🍷 Abierta para copas": resta 1 de ese vino y suma 1 a "Vino para copas".
- **📥 Cargar lo que llegó** · **📋 Contar lo que hay** (las abiertas a ojo: 0,5 = media) ·
  **✏️ Ajuste manual** (rotura, cortesía, consumo del personal) para que no se confunda con el rinde.
- En un producto unido a una botella se elige: 1 trago/copa, doble, o botella entera.

## ✅ Revisión de "Ojo" (03/12): qué se arregló

- **Python 3.10 o más nuevo** (iniciar.bat lo revisa y avisa). Antes, con 3.11, no arrancaba.
- **Bases viejas**: al prender, el sistema agrega lo que falte en orden y todo junto (si algo falla, la base
  queda como estaba). Si falta `bar.db`, avisa y NO crea un archivo vacío.
- **PIN**: además de 5 errores por persona, un celular con 10 errores en 15 minutos queda bloqueado
  (y cada vez el doble). Poner mal la contraseña del encargado desde otro celular ya no lo deja afuera.
  El primer usuario se crea solo desde la compu del sistema.
- **Recomendado**: que el sistema esté en un Wi-Fi para el personal, separado del de los clientes.
- Cobro: se puede cerrar una invitación al 100%; el descuento nunca deja la cuenta en negativo y el
  "Empleado 50%" se recalcula; avisa si hay productos sin enviar (al cerrar se dan por servidos).
- Cierre: el control del posnet suma la propina pasada con tarjeta.
- Sueldos: lo que consume el personal baja el stock; después de cobrar no se cargan consumos ni adelantos;
  quien no tiene nada para cobrar queda "liquidado".
- Carta: qué va a la barra se marca en cada producto (🍸) y no depende del nombre; los productos con
  opciones (gin, crudo, Aperol, Lugarcito) no se pueden renombrar.
- Cocina y barra: se actualizan sin recargar la página y avisan "sin conexión" si se corta el Wi-Fi.
- Después de medianoche se usa la fecha de la noche (el turno), no la del reloj.
- Copias: las de cierre no se borran nunca; la de cada hora se hace aparte, sin frenar al mozo.
- "Redondeo propina" ya no es un tipo de gasto (se contaba dos veces).

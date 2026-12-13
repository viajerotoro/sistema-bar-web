-- =============================================
-- MEJORAS sobre la estructura de SISTEMA-BAR
-- (pedidas por el equipo del bar)
-- Se ejecuta después de schema.sql y datos_prueba.sql
-- =============================================

-- 1) RECARGO DE TARJETA DE CRÉDITO
-- Cada forma de pago sabe qué recargo lleva (en %). Hoy solo Crédito: 10%.
ALTER TABLE formas_pago ADD COLUMN recargo_pct INTEGER NOT NULL DEFAULT 0;
UPDATE formas_pago SET recargo_pct = 10 WHERE nombre = 'Credito';

-- Cada pago guarda cuánto recargo se cobró (aparte del monto que cubre la cuenta).
-- Ej: cubre $20.000 de la cuenta + recargo $2.000 = se pasan $22.000 por el posnet.
ALTER TABLE pagos ADD COLUMN recargo INTEGER NOT NULL DEFAULT 0;

-- 2) COMIDA LISTA (cocina -> barra)
-- Qué categorías se preparan en la cocina (las bebidas no pasan por cocina).
ALTER TABLE categorias ADD COLUMN va_a_cocina INTEGER NOT NULL DEFAULT 0;
UPDATE categorias SET va_a_cocina = 1
WHERE nombre IN ('Sándwiches', 'Panqueques', 'Empanadas', 'Pizzas');

-- Cuándo se pidió cada renglón, cuándo la cocina lo marcó LISTO,
-- y si ya alguien vio el aviso (entró a la mesa).
ALTER TABLE detalle_pedido ADD COLUMN pedido_en TEXT;
ALTER TABLE detalle_pedido ADD COLUMN listo_en TEXT;
ALTER TABLE detalle_pedido ADD COLUMN aviso_visto INTEGER NOT NULL DEFAULT 0;

-- Lo que ya estaba cargado antes de esta mejora se da por entregado.
UPDATE detalle_pedido
SET pedido_en = (SELECT hora FROM pedidos WHERE pedidos.id = detalle_pedido.pedido_id),
    listo_en  = (SELECT hora FROM pedidos WHERE pedidos.id = detalle_pedido.pedido_id),
    aviso_visto = 1;

-- 3) EQUIPOS DE LA SEMANA
-- El encargado arma los miércoles quién trabaja cada noche (jueves, viernes, sábado).
-- Al abrir el turno, el equipo de esa fecha se carga solo en turno_empleados.
CREATE TABLE IF NOT EXISTS equipos (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    fecha TEXT NOT NULL,                 -- '2026-12-03'
    empleado_id INTEGER NOT NULL,
    FOREIGN KEY (empleado_id) REFERENCES empleados(id),
    UNIQUE (fecha, empleado_id)
);

-- 4) CAMBIO DE MESA
-- Cuando una cuenta se pasa de una mesa a otra (ej: de la 38 al Sillón), queda el historial.
CREATE TABLE IF NOT EXISTS cambios_mesa (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    pedido_id INTEGER NOT NULL,
    mesa_anterior_id INTEGER,
    mesa_nueva_id INTEGER NOT NULL,
    hora TEXT NOT NULL,
    FOREIGN KEY (pedido_id) REFERENCES pedidos(id),
    FOREIGN KEY (mesa_anterior_id) REFERENCES mesas(id),
    FOREIGN KEY (mesa_nueva_id) REFERENCES mesas(id)
);

-- 5) TRAGOS SEPARADOS POR TIPO (Gin, Fernet, Whisky, Ron, Vodka, Tequila, Vermut, Aperitivos, Licores)
-- Así, en la mesa, los tragos se eligen por grupo y no aparecen los 41 mezclados.
ALTER TABLE productos ADD COLUMN subcategoria TEXT;
UPDATE productos SET subcategoria = 'Gin' WHERE nombre IN ('Gin tonic Beefeater', 'Gin tonic Bombay', 'Gin tonic Ginebra Llave', 'Gin tonic Tanqueray', 'Martini Dry con gin');
UPDATE productos SET subcategoria = 'Fernet' WHERE nombre IN ('Fernet Branca', 'Fernet Branca Menta', 'Fernet Branca con coca');
UPDATE productos SET subcategoria = 'Whisky' WHERE nombre IN ('Whisky Jack Daniel''s', 'Whisky Jameson', 'Whisky Jim Beam', 'Whisky Johnnie Walker Black Label', 'Whisky Johnnie Walker Red Label');
UPDATE productos SET subcategoria = 'Ron' WHERE nombre IN ('Ron Bacardi', 'Ron Havana Club 3 años', 'Ron Havana Club 7 años', 'Ron Havana Club Añejo Especial', 'Cuba libre', 'Mojito cubano', 'Mojito Malibu', 'Piña colada');
UPDATE productos SET subcategoria = 'Vodka' WHERE nombre IN ('Vodka Absolut', 'Vodka Absolut saborizado', 'Vodka Smirnoff', 'Vodka Smirnoff con naranja');
UPDATE productos SET subcategoria = 'Tequila' WHERE nombre IN ('Tequila José Cuervo', 'Tequila Sunrise');
UPDATE productos SET subcategoria = 'Vermut' WHERE nombre IN ('Martini Bianco', 'Martini Rosso', 'Cinzano Rosso', 'Gancia batido con limón');
UPDATE productos SET subcategoria = 'Aperitivos' WHERE nombre IN ('Aperol', 'Aperol Spritz', 'Campari', 'Negroni', 'Cynar julep');
UPDATE productos SET subcategoria = 'Licores' WHERE nombre IN ('Amarula', 'Bailey''s', 'Tía María', 'Caña Legui', 'Coñac Reserva San Juan');

-- 6) REPARTO DE PROPINA
-- La propina (efectivo + virtual) se reparte entre TODO el equipo, redondeada al mil más cercano.
-- Si se redondea para arriba, la diferencia la pone la caja; si es para abajo, queda en la caja.
CREATE TABLE IF NOT EXISTS repartos_propina (
    turno_id INTEGER PRIMARY KEY,
    personas INTEGER NOT NULL,
    por_persona INTEGER NOT NULL,
    FOREIGN KEY (turno_id) REFERENCES turnos(id)
);

-- 7) PROPINA AL COBRAR
-- Si la propina vino con un pago ("agregá el 10%", "cobrame 7.000"), queda unida a ese pago.
-- Las que no tienen pago_id son las que se cargan a mano en Propinas (el frasco).
ALTER TABLE propinas ADD COLUMN pago_id INTEGER REFERENCES pagos(id);

-- 8) MESAS UNIDAS
-- Un grupo grande junta mesas para UNA sola cuenta (ej: Tesla + Redonda).
-- La mesa principal sigue en pedidos.mesa_id; las que se suman van acá.
CREATE TABLE IF NOT EXISTS mesas_extra (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    pedido_id INTEGER NOT NULL,
    mesa_id INTEGER NOT NULL,
    FOREIGN KEY (pedido_id) REFERENCES pedidos(id),
    FOREIGN KEY (mesa_id) REFERENCES mesas(id),
    UNIQUE (pedido_id, mesa_id)
);

-- 9) CANTIDAD DE PERSONAS EN LA MESA
ALTER TABLE pedidos ADD COLUMN personas INTEGER;

-- 10) HORA DE CADA PAGO (para no cargar dos veces el mismo pago si se toca dos veces)
ALTER TABLE pagos ADD COLUMN hora TEXT;

-- 11) NOTAS EN LA COMANDA ("con pepino", "al plato", "poco hielo")
ALTER TABLE detalle_pedido ADD COLUMN nota TEXT;
-- El crudo pasa a ser UN producto con opción "Completo / Simple" (antes eran dos, al mismo precio).
UPDATE productos SET activo = 0 WHERE nombre = 'Sándwich de jamón crudo completo';

-- 12) COMANDAS: lo que carga el mozo es un borrador hasta que toca "Enviar comanda".
-- La cocina y la barra reciben las comandas en el ORDEN EN QUE SE ENVIARON.
ALTER TABLE detalle_pedido ADD COLUMN enviado_en TEXT;
UPDATE detalle_pedido SET enviado_en = pedido_en;

-- 13) USUARIOS: administradores (contraseña, ven todo) y PIN para el personal.
-- También se guarda quién cargó cada producto.
CREATE TABLE IF NOT EXISTS administradores (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    nombre TEXT NOT NULL,
    clave_hash TEXT NOT NULL,
    activo INTEGER NOT NULL DEFAULT 1
);
ALTER TABLE empleados ADD COLUMN pin_hash TEXT;
ALTER TABLE detalle_pedido ADD COLUMN cargado_por TEXT;

-- 14) STOCK de la barra: insumos (por unidad o botella), qué productos los usan y movimientos.
CREATE TABLE IF NOT EXISTS insumos (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    nombre TEXT NOT NULL,
    tipo TEXT NOT NULL DEFAULT 'unidad',
    porciones INTEGER NOT NULL DEFAULT 1,
    minimo REAL NOT NULL DEFAULT 0,
    activo INTEGER NOT NULL DEFAULT 1
);
CREATE TABLE IF NOT EXISTS insumo_productos (
    insumo_id INTEGER NOT NULL REFERENCES insumos(id),
    producto_id INTEGER NOT NULL REFERENCES productos(id),
    porciones REAL NOT NULL DEFAULT 1,
    entera INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (insumo_id, producto_id)
);
CREATE TABLE IF NOT EXISTS movimientos_stock (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    insumo_id INTEGER NOT NULL REFERENCES insumos(id),
    fecha TEXT NOT NULL,
    tipo TEXT NOT NULL,
    envases REAL NOT NULL,
    esperado REAL,
    nota TEXT
);

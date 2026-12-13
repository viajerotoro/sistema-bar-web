-- =============================================
-- NOCHE DE DEMOSTRACIÓN (turno abierto, con la hora de AHORA)
-- Pensada para mostrar el sistema: cada pantalla tiene algo interesante.
--   Salón:   mesas ocupadas, una demorada, una con comida lista, una con 2 cuentas,
--            mesas unidas (Tesla + Redonda) y cuentas de clientes frecuentes.
--   Cocina:  comandas pendientes con notas ("al plato", "completo").
--   Ventana: 2 Coca-Cola cargadas pero SIN ENVIAR (para mostrar el botón 📤).
--   Barra:   tragos pendientes (fernet con poco hielo, gin con pomelo y naranja, Aperol con soda).
--   Cobrar:  cuentas ya cobradas con débito, crédito (recargo + propina), QR y efectivo.
--   Cierre:  una mesa que pagó $1.000 de menos (como el Sillón de julio) y un gasto.
-- Uso: crear_base.py (o reiniciar_demo.bat) la ejecuta después de schema, datos y mejoras.
-- =============================================
PRAGMA foreign_keys = ON;
BEGIN;

-- ---------- Turno abierto hace 3 horas ----------
INSERT INTO turnos (id, fecha, hora_inicio, hora_fin, caja_inicial)
VALUES (2, date('now','localtime'), strftime('%H:%M','now','localtime','-180 minutes'), NULL, 100000);

-- ---------- Equipo de esta noche (como si lo hubiera armado el miércoles) ----------
INSERT INTO equipos (fecha, empleado_id)
SELECT date('now','localtime'), id FROM empleados WHERE id IN (1, 2, 4, 5, 8);
INSERT INTO turno_empleados (turno_id, empleado_id, pago)
SELECT 2, id, pago_por_noche FROM empleados WHERE id IN (1, 2, 4, 5, 8);

-- ---------- Cuentas ----------
-- 101-107: abiertas  ·  201-205: ya cobradas y cerradas
INSERT INTO pedidos (id, turno_id, mesa_id, cliente_id, hora, cerrado, hora_cierre, personas) VALUES
 (101, 2, (SELECT id FROM mesas WHERE nombre='Ventana'),    NULL, datetime('now','localtime','-95 minutes'),  0, NULL, 2),
 (102, 2, (SELECT id FROM mesas WHERE nombre='Tesla'),      NULL, datetime('now','localtime','-40 minutes'),  0, NULL, 8),
 (103, 2, (SELECT id FROM mesas WHERE nombre='VIP'),        NULL, datetime('now','localtime','-70 minutes'),  0, NULL, 4),
 (104, 2, (SELECT id FROM mesas WHERE nombre='VIP'),        NULL, datetime('now','localtime','-30 minutes'),  0, NULL, 2),
 (105, 2, (SELECT id FROM mesas WHERE nombre='Principito'), NULL, datetime('now','localtime','-125 minutes'), 0, NULL, 3),
 (106, 2, NULL, 1,                                                datetime('now','localtime','-50 minutes'),  0, NULL, 1),
 (107, 2, NULL, 2,                                                datetime('now','localtime','-20 minutes'),  0, NULL, 1),
 (201, 2, (SELECT id FROM mesas WHERE nombre='Puerta'),     NULL, datetime('now','localtime','-170 minutes'), 1, datetime('now','localtime','-110 minutes'), 2),
 (202, 2, (SELECT id FROM mesas WHERE nombre='Sótano'),     NULL, datetime('now','localtime','-160 minutes'), 1, datetime('now','localtime','-90 minutes'),  2),
 (203, 2, (SELECT id FROM mesas WHERE nombre='Biblioteca'), NULL, datetime('now','localtime','-150 minutes'), 1, datetime('now','localtime','-80 minutes'),  4),
 (204, 2, (SELECT id FROM mesas WHERE nombre='Reloj'),      NULL, datetime('now','localtime','-140 minutes'), 1, datetime('now','localtime','-60 minutes'),  2),
 (205, 2, (SELECT id FROM mesas WHERE nombre='Sillón'),     NULL, datetime('now','localtime','-130 minutes'), 1, datetime('now','localtime','-45 minutes'),  3);

-- Tesla y Redonda unidas: un grupo de 8 con una sola cuenta
INSERT INTO mesas_extra (pedido_id, mesa_id) VALUES (102, (SELECT id FROM mesas WHERE nombre='Redonda'));

-- La pareja de Teléfono se pasó al VIP con sus amigos: misma mesa, cuentas separadas
INSERT INTO cambios_mesa (pedido_id, mesa_anterior_id, mesa_nueva_id, hora) VALUES
 (104, (SELECT id FROM mesas WHERE nombre='Teléfono'), (SELECT id FROM mesas WHERE nombre='VIP'),
  datetime('now','localtime','-10 minutes'));

-- ---------- Productos de cada cuenta (con su nota, si tiene) ----------
INSERT INTO detalle_pedido (pedido_id, producto_id, cantidad, precio_unitario, nota)
SELECT p.pid, pr.id, p.cant, CAST(pr.precio AS INTEGER), p.nota FROM (
  SELECT 101 AS pid, 'Pizza rúcula (media)' AS nom, 1 AS cant, NULL AS nota UNION ALL
  SELECT 101, 'Patagonia Amber Lager 730 cm3', 2, NULL UNION ALL
  SELECT 102, 'Gin tonic Beefeater', 2, 'Pepino' UNION ALL
  SELECT 102, 'Gin tonic Beefeater', 2, 'Pomelo + Naranja' UNION ALL
  SELECT 102, 'Lugarcito', 1, 'Al plato' UNION ALL
  SELECT 102, 'Sándwich de jamón crudo', 2, 'Completo (tomate y mayonesa)' UNION ALL
  SELECT 102, 'Patagonia Amber Lager 730 cm3', 3, NULL UNION ALL
  SELECT 103, 'Empanada criolla', 6, NULL UNION ALL
  SELECT 103, 'Té', 2, NULL UNION ALL
  SELECT 104, 'Fernet Branca con coca', 2, 'Poco hielo' UNION ALL
  SELECT 105, 'Gin tonic Tanqueray', 3, 'Pepino' UNION ALL
  SELECT 105, 'Pizza mozzarella (entera)', 1, NULL UNION ALL
  SELECT 106, 'Patagonia Amber Lager 730 cm3', 1, NULL UNION ALL
  SELECT 107, 'Aperol', 1, 'Con soda' UNION ALL
  SELECT 201, 'Pizza mozzarella (entera)', 1, NULL UNION ALL
  SELECT 201, 'Patagonia Amber Lager 730 cm3', 2, NULL UNION ALL
  SELECT 202, 'Gin tonic Tanqueray', 2, 'Pepino + Pomelo' UNION ALL
  SELECT 203, 'Empanada criolla', 6, NULL UNION ALL
  SELECT 203, 'Fernet Branca con coca', 3, NULL UNION ALL
  SELECT 204, 'Aperol Spritz', 2, NULL UNION ALL
  SELECT 204, 'Lugarcito', 1, 'En pan' UNION ALL
  SELECT 205, 'Cuba libre', 2, NULL UNION ALL
  SELECT 205, 'Pizza rúcula (media)', 1, NULL
) p JOIN productos pr ON pr.nombre = p.nom;

-- Hora en que se pidió cada cosa = hora en que se abrió la cuenta
UPDATE detalle_pedido
SET pedido_en = (SELECT hora FROM pedidos WHERE pedidos.id = detalle_pedido.pedido_id)
WHERE pedido_id > 100;

-- Todo lo de la demo ya se mandó a la cocina o a la barra a la hora en que se pidió
UPDATE detalle_pedido SET enviado_en = pedido_en WHERE pedido_id > 100;

-- Lo de las cuentas cerradas ya se entregó, y las bebidas no pasan por cocina
UPDATE detalle_pedido SET listo_en = pedido_en, aviso_visto = 1
WHERE pedido_id >= 201 OR (pedido_id > 100 AND producto_id IN (
  SELECT productos.id FROM productos JOIN categorias ON categorias.id = productos.categoria_id
  WHERE categorias.va_a_cocina = 0));

-- Tragos que la barra todavía no preparó: aparecen en la pantalla Barra
UPDATE detalle_pedido SET listo_en = NULL, aviso_visto = 0
WHERE (pedido_id = 104)
   OR (pedido_id = 107)
   OR (pedido_id = 102 AND nota = 'Pomelo + Naranja');

-- Hace 5 minutos el VIP pidió OTRO fernet: es una comanda nueva, al final de la cola
INSERT INTO detalle_pedido (pedido_id, producto_id, cantidad, precio_unitario, pedido_en, nota)
SELECT 104, id, 1, CAST(precio AS INTEGER), datetime('now','localtime','-5 minutes'), NULL
FROM productos WHERE nombre = 'Fernet Branca con coca';
UPDATE detalle_pedido SET enviado_en = pedido_en WHERE enviado_en IS NULL AND pedido_id = 104;

-- Ventana acaba de pedir 2 Coca-Cola y el mozo todavía NO tocó "Enviar comanda":
-- en el salón aparece "⚠️ 2 sin enviar" y en la barra no figuran.
INSERT INTO detalle_pedido (pedido_id, producto_id, cantidad, precio_unitario, pedido_en, nota)
SELECT 101, id, 2, CAST(precio AS INTEGER), datetime('now','localtime','-1 minutes'), NULL
FROM productos WHERE nombre = 'Coca-Cola';

-- Las empanadas del VIP salieron de la cocina hace 1 minuto: aviso de comida lista
UPDATE detalle_pedido SET listo_en = datetime('now','localtime','-1 minutes'), aviso_visto = 0
WHERE pedido_id = 103 AND producto_id = (SELECT id FROM productos WHERE nombre = 'Empanada criolla');

-- ---------- Pagos de las cuentas cerradas ----------
-- Total de cada cuenta, para no escribir los montos a mano
CREATE TEMP TABLE totales AS
SELECT pedido_id, SUM(cantidad * precio_unitario) AS total FROM detalle_pedido
WHERE pedido_id >= 201 GROUP BY pedido_id;

INSERT INTO pagos (pedido_id, forma_pago_id, monto, recargo, hora)
SELECT 201, 2, total, 0, datetime('now','localtime','-110 minutes') FROM totales WHERE pedido_id = 201;   -- Débito
-- Crédito con "agregá el 10%": propina 10% y recargo 10% sobre cuenta + propina
INSERT INTO pagos (pedido_id, forma_pago_id, monto, recargo, hora)
SELECT 202, 3, total, CAST(ROUND((total + ROUND(total * 0.10)) * 0.10) AS INTEGER),
       datetime('now','localtime','-90 minutes') FROM totales WHERE pedido_id = 202;
INSERT INTO propinas (turno_id, forma_pago_id, monto, pago_id)
SELECT 2, 3, CAST(ROUND(total * 0.10) AS INTEGER), last_insert_rowid() FROM totales WHERE pedido_id = 202;
INSERT INTO pagos (pedido_id, forma_pago_id, monto, recargo, hora)
SELECT 203, 1, total, 0, datetime('now','localtime','-80 minutes') FROM totales WHERE pedido_id = 203;   -- Efectivo
INSERT INTO pagos (pedido_id, forma_pago_id, monto, recargo, hora)
SELECT 204, 4, total, 0, datetime('now','localtime','-60 minutes') FROM totales WHERE pedido_id = 204;   -- QR
-- El Sillón pagó $1.000 de menos (como en julio): el cierre lo va a marcar
INSERT INTO pagos (pedido_id, forma_pago_id, monto, recargo, hora)
SELECT 205, 1, total - 1000, 0, datetime('now','localtime','-45 minutes') FROM totales WHERE pedido_id = 205;

-- ---------- Gastos y propina del frasco ----------
INSERT INTO gastos (turno_id, tipo, descripcion, monto) VALUES (2, 'Insumos', 'Hielo', 12000);
INSERT INTO propinas (turno_id, forma_pago_id, monto, pago_id) VALUES (2, 1, 8000, NULL);

-- ---------- Stock de la barra (contado antes de abrir) ----------
-- Por unidad: cervezas, gaseosas y vinos (menos lo que se hace en el bar)
INSERT INTO insumos (nombre, tipo, porciones, minimo)
SELECT productos.nombre, 'unidad', 1, 3 FROM productos
JOIN categorias ON categorias.id = productos.categoria_id
WHERE productos.activo = 1
  AND categorias.nombre IN ('Cervezas','Gaseosas','Vinos tintos','Vinos blancos','Vinos espumantes')
  AND productos.nombre NOT IN ('Jugo de naranja','Limonada','Pomelada') AND productos.nombre NOT LIKE 'Copa de vino%';
INSERT INTO insumo_productos (insumo_id, producto_id, porciones, entera)
SELECT insumos.id, productos.id, 1, 1 FROM insumos JOIN productos ON productos.nombre = insumos.nombre
WHERE insumos.tipo = 'unidad';

-- Botellas: NO se dice cuántos tragos salen (no se mide): el sistema lo aprende con los conteos.
-- "Vino para copas" = las botellas abiertas para copas (Lainé, o La Linda si no hay Lainé).
INSERT INTO insumos (nombre, tipo, porciones, minimo) VALUES
 ('Fernet Branca', 'botella', 1, 2),
 ('Gin Beefeater', 'botella', 1, 1),
 ('Gin Tanqueray', 'botella', 1, 1),
 ('Aperol', 'botella', 1, 1),
 ('Vino para copas', 'botella', 1, 2);
INSERT INTO insumo_productos (insumo_id, producto_id, porciones)
SELECT insumos.id, productos.id, 1 FROM insumos, productos
WHERE (insumos.nombre = 'Fernet Branca' AND productos.nombre LIKE 'Fernet Branca%')
   OR (insumos.nombre = 'Gin Beefeater' AND productos.nombre = 'Gin tonic Beefeater')
   OR (insumos.nombre = 'Gin Tanqueray' AND productos.nombre = 'Gin tonic Tanqueray')
   OR (insumos.nombre = 'Aperol' AND productos.nombre IN ('Aperol', 'Aperol Spritz'))
   OR (insumos.nombre = 'Vino para copas' AND productos.nombre LIKE 'Copa de vino%');

-- Conteo de antes de abrir: 12 de cada cosa por unidad, y las botellas
INSERT INTO movimientos_stock (insumo_id, fecha, tipo, envases)
SELECT id, datetime('now','localtime','-200 minutes'), 'conteo',
       CASE nombre WHEN 'Fernet Branca' THEN 3 WHEN 'Gin Beefeater' THEN 2 WHEN 'Gin Tanqueray' THEN 1
                   WHEN 'Aperol' THEN 2 WHEN 'Vino para copas' THEN 4
                   WHEN 'Patagonia Amber Lager 730 cm3' THEN 10 ELSE 12 END
FROM insumos;

COMMIT;

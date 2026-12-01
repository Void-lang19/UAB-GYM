"""Actualizaciones del esquema para bases creadas con versiones anteriores.

``db.create_all()`` crea las tablas que faltan, pero no agrega columnas nuevas
a tablas existentes. Estas funciones completan esos cambios sin borrar datos y
se pueden ejecutar varias veces.
"""

from sqlalchemy import inspect, text


def asegurar_relacion_entrenador(engine) -> bool:
    """Agrega membresias.entrenador_id con su clave foránea si todavía no existe.

    Devuelve True cuando aplicó el cambio y False cuando ya estaba aplicado.
    """
    inspector = inspect(engine)
    if "membresias" not in inspector.get_table_names():
        return False
    columnas = {columna["name"] for columna in inspector.get_columns("membresias")}
    if "entrenador_id" in columnas:
        return False

    es_mysql = engine.dialect.name in ("mysql", "mariadb")
    with engine.begin() as conexion:
        if es_mysql:
            conexion.execute(text(
                "ALTER TABLE membresias ADD COLUMN entrenador_id INT NULL AFTER plan_id"
            ))
            conexion.execute(text(
                "CREATE INDEX ix_membresias_entrenador ON membresias (entrenador_id)"
            ))
            conexion.execute(text(
                "ALTER TABLE membresias ADD CONSTRAINT fk_membresias_entrenador "
                "FOREIGN KEY (entrenador_id) REFERENCES entrenadores (id) "
                "ON DELETE RESTRICT"
            ))
        else:
            # SQLite (pruebas): admite la columna con su referencia al crearla.
            conexion.execute(text(
                "ALTER TABLE membresias ADD COLUMN entrenador_id INTEGER "
                "REFERENCES entrenadores (id) ON DELETE RESTRICT"
            ))
            conexion.execute(text(
                "CREATE INDEX ix_membresias_entrenador ON membresias (entrenador_id)"
            ))
    return True

"""Relación entrenadores 1 : N membresías y su uso en vistas, reportes y migración."""

from datetime import date, timedelta
from decimal import Decimal
import os
import unittest
from unittest.mock import patch

from flask import Flask
from flask_appbuilder import AppBuilder
from flask_appbuilder.security.manager import AUTH_DB
from sqlalchemy import create_engine, inspect, text

import app as app_module
from app import db
from app.migraciones import asegurar_relacion_entrenador
from app.models import Entrenador, Membresia, Plan, Socio
from app.services import preparar_membresia, renovar_membresia
from app.views.entrenadores import EntrenadorModelView
from app.views.membresias import MembresiaModelView
from app.views.socios import SocioModelView
from tests._modulos_support import app, crear_datos_basicos, limpiar_base
from tests._reportes_support import ReporteDatosTest

TABLAS_DOMINIO = {"socios", "entrenadores", "planes", "membresias", "pagos", "asistencias"}


def nuevo_entrenador(documento="ENT-1", estado="activo"):
    entrenador = Entrenador(
        nombres="Marcos", apellidos="Prueba", documento_identidad=documento,
        especialidad="Funcional", fecha_contratacion=date(2025, 1, 10), estado=estado,
    )
    db.session.add(entrenador)
    db.session.commit()
    return entrenador


class EsquemaRelacionadoTests(unittest.TestCase):
    def test_las_seis_tablas_del_dominio_estan_conectadas_por_claves_foraneas(self):
        relaciones = set()
        for tabla in db.metadata.sorted_tables:
            if tabla.name not in TABLAS_DOMINIO:
                continue
            for fk in tabla.foreign_keys:
                relaciones.add((tabla.name, fk.column.table.name))
        conectadas = {origen for origen, _ in relaciones} | {destino for _, destino in relaciones}
        self.assertEqual(conectadas, TABLAS_DOMINIO)
        self.assertIn(("membresias", "entrenadores"), relaciones)

    def test_clave_foranea_de_entrenador_es_opcional_y_restrictiva(self):
        columna = Membresia.__table__.c.entrenador_id
        self.assertTrue(columna.nullable)
        (fk,) = columna.foreign_keys
        self.assertEqual(fk.target_fullname, "entrenadores.id")
        self.assertEqual(fk.ondelete, "RESTRICT")
        self.assertIs(Entrenador.membresias.property.mapper.class_, Membresia)

    def test_vistas_muestran_la_relacion(self):
        for columnas in (MembresiaModelView.list_columns, MembresiaModelView.show_columns,
                         MembresiaModelView.add_columns, MembresiaModelView.edit_columns,
                         MembresiaModelView.search_columns):
            self.assertIn("entrenador", columnas)
        self.assertIn(MembresiaModelView, EntrenadorModelView.related_views)
        self.assertIn(MembresiaModelView, SocioModelView.related_views)


class ReglasEntrenadorTests(unittest.TestCase):
    def setUp(self):
        self.context = app.app_context()
        self.context.push()
        limpiar_base()
        self.socio, self.plan = crear_datos_basicos()
        self.entrenador = nuevo_entrenador()

    def tearDown(self):
        db.session.remove()
        self.context.pop()

    def crear(self, **datos):
        membresia = Membresia(socio_id=self.socio.id, plan_id=self.plan.id, fecha_inicio=date.today(), **datos)
        preparar_membresia(membresia)
        db.session.add(membresia)
        db.session.commit()
        return membresia

    def test_asigna_entrenador_activo_por_clave_o_por_relacion(self):
        membresia = self.crear(entrenador_id=self.entrenador.id)
        self.assertEqual(membresia.entrenador, self.entrenador)
        self.assertEqual(self.entrenador.membresias, [membresia])
        otro_socio = Socio(nombres="Luis", apellidos="Prueba", documento_identidad="TEST-2")
        db.session.add(otro_socio)
        db.session.commit()
        segunda = Membresia(socio=otro_socio, plan=self.plan, entrenador=self.entrenador, fecha_inicio=date.today())
        preparar_membresia(segunda)
        self.assertEqual(segunda.entrenador_id, self.entrenador.id)

    def test_la_membresia_sin_entrenador_sigue_siendo_valida(self):
        membresia = self.crear()
        self.assertIsNone(membresia.entrenador_id)

    def test_rechaza_entrenador_inactivo_o_inexistente_en_contrato_nuevo(self):
        inactivo = nuevo_entrenador("ENT-2", "inactivo")
        with self.assertRaisesRegex(ValueError, "inactivo"):
            preparar_membresia(Membresia(socio_id=self.socio.id, plan_id=self.plan.id,
                                         fecha_inicio=date.today(), entrenador_id=inactivo.id))
        with self.assertRaisesRegex(ValueError, "no existe"):
            preparar_membresia(Membresia(socio_id=self.socio.id, plan_id=self.plan.id,
                                         fecha_inicio=date.today(), entrenador_id=999))

    def test_edicion_conserva_entrenador_desactivado_pero_no_permite_cambiar_a_uno_inactivo(self):
        membresia = self.crear(entrenador_id=self.entrenador.id)
        # Como en Flask-AppBuilder, el id se conoce antes de aplicar el formulario.
        membresia_id, entrenador_id = membresia.id, self.entrenador.id
        self.entrenador.estado = "inactivo"
        db.session.commit()
        membresia.observaciones = "Edición posterior"
        preparar_membresia(membresia, excluir_id=membresia_id)
        self.assertEqual(membresia.entrenador_id, entrenador_id)
        db.session.commit()

        inactivo = nuevo_entrenador("ENT-3", "inactivo")
        membresia = db.session.get(Membresia, membresia_id)
        membresia.entrenador = inactivo
        with self.assertRaisesRegex(ValueError, "inactivo"):
            preparar_membresia(membresia, excluir_id=membresia_id)
        db.session.rollback()

        membresia = db.session.get(Membresia, membresia_id)
        membresia.entrenador = None
        preparar_membresia(membresia, excluir_id=membresia_id)
        db.session.commit()
        self.assertIsNone(membresia.entrenador_id)

    def test_renovacion_conserva_solo_entrenador_activo(self):
        membresia = self.crear(entrenador_id=self.entrenador.id)
        renovada = renovar_membresia(membresia)
        self.assertEqual(renovada.entrenador_id, self.entrenador.id)
        self.entrenador.estado = "inactivo"
        db.session.commit()
        otra = renovar_membresia(renovada)
        self.assertIsNone(otra.entrenador_id)


class ReporteEntrenadorTests(ReporteDatosTest):
    def test_reporte_muestra_y_filtra_por_entrenador(self):
        marcos = nuevo_entrenador("ENT-R1")
        self.datos["vigente"].entrenador = marcos
        db.session.commit()
        resultado = self.reporte("membresias", entrenador_id=marcos.id)
        self.assertEqual(resultado["indicadores"]["total"], 1)
        (fila,) = resultado["pagina"].filas
        self.assertEqual(fila["entrenador"], "Marcos Prueba")
        sin_filtro = self.reporte("membresias")
        self.assertEqual(sin_filtro["indicadores"]["total"], 5)
        self.assertIn(None, {f["entrenador"] for f in sin_filtro["pagina"].filas})
        contenido = self.csv("membresias", entrenador_id=marcos.id)
        if isinstance(contenido, bytes):
            contenido = contenido.decode("utf-8-sig")
        self.assertIn("Entrenador", contenido)
        self.assertIn("Marcos Prueba", contenido)


class MigracionTests(unittest.TestCase):
    def test_agrega_la_columna_a_una_base_anterior_una_sola_vez(self):
        motor = create_engine("sqlite://")
        with motor.begin() as conexion:
            conexion.execute(text("CREATE TABLE entrenadores (id INTEGER PRIMARY KEY)"))
            conexion.execute(text("CREATE TABLE membresias (id INTEGER PRIMARY KEY, plan_id INTEGER)"))
            conexion.execute(text("INSERT INTO membresias (id, plan_id) VALUES (1, 1)"))
        self.assertTrue(asegurar_relacion_entrenador(motor))
        self.assertFalse(asegurar_relacion_entrenador(motor))
        columnas = {c["name"] for c in inspect(motor).get_columns("membresias")}
        self.assertIn("entrenador_id", columnas)
        with motor.connect() as conexion:
            self.assertEqual(conexion.execute(text("SELECT COUNT(*) FROM membresias")).scalar(), 1)
        motor.dispose()


class FormularioMembresiaTests(unittest.TestCase):
    """Recorrido completo por HTTP: crear membresía con entrenador y verla en su ficha."""

    @classmethod
    def setUpClass(cls):
        configuracion = {
            "SECRET_KEY": "relacion-test-" + "x" * 48,
            "SQLALCHEMY_DATABASE_URI": "sqlite://",
            "SQLALCHEMY_TRACK_MODIFICATIONS": False,
            "APP_NAME": "UAB GYM", "APP_THEME": "",
            "BABEL_DEFAULT_LOCALE": "es", "BABEL_DEFAULT_TIMEZONE": "America/La_Paz",
            "BABEL_TRANSLATION_DIRECTORIES": os.path.abspath("app/translations"),
            "LANGUAGES": {"es": {"flag": "es", "name": "Español (Latinoamérica)"}},
            "AUTH_TYPE": AUTH_DB, "AUTH_ROLE_ADMIN": "Admin",
            "AUTH_USER_REGISTRATION": False, "WTF_CSRF_ENABLED": False, "TESTING": True,
        }
        with (
            patch.object(app_module, "load_config", return_value=configuracion),
            patch.object(app_module, "appbuilder", AppBuilder()),
        ):
            cls.app = app_module.create_app()
            cls.sm = app_module.appbuilder.sm
        with cls.app.app_context():
            db.create_all()
            cls.sm.add_user("admin-relacion", "Prueba", "Admin", "admin@example.test",
                            cls.sm.find_role("Admin"), password="solo-pruebas-relacion")
            socio = Socio(nombres="Ana", apellidos="Formulario", documento_identidad="FORM-1")
            plan = Plan(nombre="Mensual formulario", duracion_dias=30, precio=Decimal("150.00"))
            activo = Entrenador(nombres="Paola", apellidos="Activa", documento_identidad="FORM-E1",
                                especialidad="Fuerza", fecha_contratacion=date(2025, 2, 1))
            inactivo = Entrenador(nombres="Rita", apellidos="Inactiva", documento_identidad="FORM-E2",
                                  especialidad="Yoga", fecha_contratacion=date(2025, 2, 1), estado="inactivo")
            db.session.add_all([socio, plan, activo, inactivo])
            db.session.commit()
            cls.ids = {"socio": socio.id, "plan": plan.id, "activo": activo.id, "inactivo": inactivo.id}

    @classmethod
    def tearDownClass(cls):
        with cls.app.app_context():
            db.session.remove()
            db.engine.dispose()

    def test_crear_membresia_con_entrenador_y_ver_la_ficha_del_entrenador(self):
        cliente = self.app.test_client()
        cliente.post("/login/", data={"username": "admin-relacion", "password": "solo-pruebas-relacion"})

        formulario = cliente.get("/membresias/add")
        self.assertEqual(formulario.status_code, 200)
        self.assertIn("Paola Activa".encode(), formulario.data)
        self.assertNotIn("Rita Inactiva".encode(), formulario.data)

        respuesta = cliente.post("/membresias/add", data={
            "socio": str(self.ids["socio"]), "plan": str(self.ids["plan"]),
            "entrenador": str(self.ids["activo"]),
            "fecha_inicio": (date.today() + timedelta(days=1)).isoformat(),
            "observaciones": "Creada desde la prueba",
        })
        self.assertEqual(respuesta.status_code, 302)
        with self.app.app_context():
            membresia = db.session.execute(
                db.select(Membresia).where(Membresia.observaciones == "Creada desde la prueba")
            ).scalar_one()
            self.assertEqual(membresia.entrenador_id, self.ids["activo"])

        listado = cliente.get("/membresias/list/")
        self.assertIn("Paola Activa".encode(), listado.data)
        ficha = cliente.get(f"/entrenadores/show/{self.ids['activo']}")
        self.assertEqual(ficha.status_code, 200)
        self.assertIn("Ana Formulario".encode(), ficha.data)


if __name__ == "__main__":
    unittest.main()

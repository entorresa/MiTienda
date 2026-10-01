from odoo import api, models, fields
from odoo.exceptions import ValidationError
from ..services.request_api_mitienda import RequestApiMiTienda
from ..services.sync_api_mitienda import SyncAPIMiTienda
from datetime import timedelta
import logging

_logger = logging.getLogger(__name__)

class WizardMiTiendaPeVentas(models.TransientModel):
    _name = "wizard.mitienda.pe.ventas"
    _description = "Sincronización manual de ventas"

    conexion_id = fields.Many2one(string='Conexión', comodel_name="mitienda.pe.conexion")
    fecha_inicio = fields.Date(string="Fecha inicio", required=True, default= fields.Date.today())
    fecha_fin = fields.Date(string="Fecha fin", required=True, default=fields.Date.today())
    url = fields.Char(string='API Host', related='conexion_id.url', readonly=True)
    entorno = fields.Selection(string='Entorno', related='conexion_id.entorno', readonly=True)
    total_por_sincronizar = fields.Integer(string="Total ventas para sincronizar", default=0)

    @api.constrains('fecha_inicio', 'fecha_fin')
    def validar(self):
        for record in self:
            if record.fecha_fin and record.fecha_inicio and record.fecha_fin < record.fecha_inicio:
                raise ValidationError("Fecha inicio debe ser igual o anterior a fecha fin")

    def reiniciar_verificacion(self):
        self.write({
            'total_por_sincronizar': 0,
        })
        return {
            'type': 'ir.actions.act_window',
            'res_model': self._name,
            'res_id':self.id,
            'view_mode':'form',
            'target': 'new',
        }

    def verificar(self):
        self.write({
            'total_por_sincronizar': 0,
        })
        respuesta = RequestApiMiTienda(self.env).buscar_ventas(fecha_inicio=self.fecha_inicio, fecha_fin=self.fecha_fin)
        if respuesta.get('success', False):
            self.write({
                'total_por_sincronizar': respuesta['pagination']['total'],
            })
            return {
                'type': 'ir.actions.act_window',
                'res_model': self._name,
                'res_id':self.id,
                'view_mode':'form',
                'target': 'new',
            }
        else:
            return {
                'type': 'ir.actions.client',
                'tag': 'display_notification',
                'params': {
                    'title': 'Error',
                    'message': respuesta['error']['message'] if respuesta.get('success', False) is False else 'Error de conexión con la API',
                    'type': 'danger',
                    'sticky': False,
                },
            }
    def sincronizar(self):
        return SyncAPIMiTienda(self.env).sincronizar_ventas(fecha_inicio=self.fecha_inicio, fecha_fin=self.fecha_fin)

    def default_get(self, fields_list):
        conexion = RequestApiMiTienda(self.env)
        if conexion.conexion_id:
            res = super().default_get(fields_list)
            res['conexion_id'] = conexion.conexion_id.id
            return res
        raise ValidationError('Debe establecer una conexión activa para la compañía actual')

    @api.model
    def cron_sincronizar_venta(self):
        sync = SyncAPIMiTienda(self.env)
        rango_dias = sync.conexion_id.rango_dias if sync.conexion_id else 0
        fecha_inicio = fields.Date.today() - timedelta(days=rango_dias)
        _logger.info('@@@@@ DEBUG cron, rango_dias=%s, fecha_inicio=%s', rango_dias, fecha_inicio)
        return sync.sincronizar_ventas(fecha_inicio=fecha_inicio, headless=True)

from odoo import api, models, fields
from odoo.exceptions import ValidationError
from ..services.request_api_mitienda import RequestApiMiTienda

class MiTiendaPeConexion(models.Model):
    _name = "mitienda.pe.conexion"

    name = fields.Char(string='Conexión', compute='_compute_name', store=False)
    url = fields.Char(string='API Host', required=True, default="https://publicapi.mitienda.pe/api/v1")
    entorno = fields.Selection(
        string='Entorno',
        selection=[
            ('pruebas', 'Pruebas'),
            ('produccion', 'Producción'),
        ],
        default='pruebas',
        required=True,
    )
    token = fields.Char(string='Token API', required=True)
    token_expiracion = fields.Date(string='Expiración token')
    timeout_api = fields.Integer(string='Timeout HTTP', required=True, default=30)
    activo = fields.Boolean(string='Activo', default=True)
    company_id = fields.Many2one(string='Compañía', comodel_name='res.company', default=lambda self: self.env.company.id, required=True)
    sync_cliente_logica = fields.Selection(
        string='Lógica de sincronización',
        required=True,
        selection=[
            ('registrar_nuevo', 'Registrar nuevos clientes'),
            ('cliente_predefinido', 'Usar cliente predefinido'),
        ],
        default='registrar_nuevo'
    )
    sync_cliente_predefinido = fields.Many2one(comodel_name='res.partner', string='Cliente predefinido', domain="[('company_id','=', company_id)]")
    sync_venta_logica = fields.Selection(
        selection=[
            ('cotizacion', 'Registrar cotizaciones'),
            ('venta', 'Registrar ventas'),
            ('factura_borrador', 'Registrar ventas y facturas en borrador'),
            ('factura_publicada', 'Registrar ventas y facturas publicadas'),
        ],
        default="factura_publicada",
        string='Lógica de sincronización',
        required=True,
    )
    mensaje_sync_cliente = fields.Char(string="mensaje", compute='_mensaje_sync_cliente', store=False)

    rango_dias = fields.Integer(string="Rango de días", required=True, default=2)

    @api.constrains('rango_dias')
    def _check_rango_dias(self):
        for rec in self:
            if rec.rango_dias < 0 or rec.rango_dias > 7:
                raise ValidationError("El rango de días debe estar entre 0 y 7")

    @api.depends('url', 'entorno')
    def _compute_name(self):
        for record in self:
            entorno = dict(self._fields['entorno'].selection).get(record.entorno)
            record.name = f'{entorno} - {record.url}'

    @api.model_create_multi
    def create(self, vals_list):
        for vals in vals_list:
            if vals.get('url'):
                vals['url'] = vals['url'].rstrip('/')
        return super().create(vals_list)

    def write(self, vals):
        if vals.get('url'):
            vals['url'] = vals['url'].rstrip('/')
        return super().write(vals)

    @api.constrains('timeout_api', 'activo')
    def validacion(self):
        for record in self:
            if record.timeout_api <= 0:
                raise ValidationError("Timeout HTTP debe ser mayor a 0")
            conexiones = self.search([('id', '!=', record.id)])
            if record.activo and len(conexiones)>0:
                conexiones.write({'activo': False})

    @api.depends('sync_cliente_logica')
    def _mensaje_sync_cliente(self):
        for record in self:
            if record.sync_cliente_logica and record.sync_cliente_logica == 'registrar_nuevo':
                record.mensaje_sync_cliente = 'Se registran nuevos clientes tomando como base los datos de correo electrónico y número de documento'
            else:
                record.mensaje_sync_cliente = None

    def probar_conexion(self):
        return RequestApiMiTienda(self.env).probar_conexion()

    def unlink(self):
        for record in self:
            if record.activo:
                raise ValidationError("No se puede eliminar un registro en estado activo")
        return super().unlink()
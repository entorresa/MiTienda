from odoo import api, models, fields
from ..services.request_api_mitienda import RequestApiMiTienda

class ProductTemplate(models.Model):
    _inherit = "product.template"

    mitienda_id = fields.Integer(string='ID', compute='_compute_mitienda_id', inverse='_set_mitienda_id', store=True, copy=False)
    mitienda_sku = fields.Char(string='SKU', compute='_compute_mitienda_sku', inverse='_set_mitienda_sku', store=True, tracking=True, copy=False)
    mitienda_sincronizar_stock = fields.Boolean(string="Sincronizar stock", compute='_compute_sincronizar_stock', inverse='_set_sincronizar_stock', store=True, default=False, copy=False, tracking=True)

    @api.depends('product_variant_ids.mitienda_sku')
    def _compute_mitienda_sku(self):
        self._compute_template_field_from_variant_field('mitienda_sku')

    def _set_mitienda_sku(self):
        self._set_product_variant_field('mitienda_sku')

    @api.depends('product_variant_ids.mitienda_id')
    def _compute_mitienda_id(self):
        self._compute_template_field_from_variant_field('mitienda_id')

    def _set_mitienda_id(self):
        self._set_product_variant_field('mitienda_id')

    @api.depends('product_variant_ids.mitienda_sincronizar_stock')
    def _compute_sincronizar_stock(self):
        self._compute_template_field_from_variant_field('mitienda_sincronizar_stock')

    def _set_sincronizar_stock(self):
        self._set_product_variant_field('mitienda_sincronizar_stock')

    def _get_related_fields_variant_template(self):
        """ Return a list of fields present on template and variants models and that are related"""
        res = super()._get_related_fields_variant_template()
        res.extend(['mitienda_sku', 'mitienda_id', 'mitienda_sincronizar_stock'])
        return res

    def verificar_sku(self):
        if self.mitienda_sku and self.product_variant_count == 1:
            return self.product_variant_ids[0].verificar_sku()

class ProductProduct(models.Model):
    _inherit = "product.product"

    mitienda_id = fields.Integer(string='ID', copy=False)
    mitienda_sku = fields.Char(string='SKU', tracking=True, copy=False)
    mitienda_sincronizar_stock = fields.Boolean(string="Sincronizar stock", default=False, copy=False, tracking=True)

    def verificar_sku(self):
        if self.mitienda_sku:
            es_variante = self.product_tmpl_id.product_variant_count > 1
            if es_variante:
                respuesta = RequestApiMiTienda(self.env).buscar_variante_producto(sku=self.mitienda_sku)
                if respuesta['success'] is True:
                    variante = next((v for v in respuesta['data'] if v.get('sku') == self.mitienda_sku), None)
                    if variante:
                        respuesta['data'] = variante
                    else:
                        respuesta['success'] = False
                        respuesta['error']['message'] = 'SKU inexistente'
            else:
                respuesta = RequestApiMiTienda(self.env).buscar_producto(sku=self.mitienda_sku)
            if respuesta['success'] is True:
                mensaje = 'SKU verificado'
                if self.mitienda_id != respuesta['data']['id']:
                    self.write({
                        'mitienda_id': respuesta['data']['id'],
                        'mitienda_sincronizar_stock': not es_variante and respuesta.get('data', {}).get('unlimited_stock', True) is False and respuesta.get('data', {}).get('has_variation_attributes', True) is False,
                    })
                if respuesta.get('data', {}).get('unlimited_stock', True) or respuesta.get('data', {}).get('has_variation_attributes', True):
                    self.write({
                        'mitienda_sincronizar_stock': False,
                    })
                    if respuesta.get('data', {}).get('unlimited_stock', True):
                        mensaje += '. Producto con stock ilimitado en MiTienda'
                    else:
                        mensaje += '. Producto con variantes en MiTienda'
                else:
                    mensaje += f". Stock actual en MiTienda: {respuesta.get('data', {}).get('stock', 0)} unidades"
            if respuesta['success'] is False:
                mensaje = respuesta['error']['message']
                if self.mitienda_id > 0:
                    self.write({
                        'mitienda_id': False,
                        'mitienda_sincronizar_stock': False,
                    })
            return {
                'type': 'ir.actions.client',
                'tag': 'display_notification',
                'params': {
                    'title': 'Error' if respuesta['success'] is False else 'Éxito',
                    'message': mensaje,
                    'type': 'danger' if respuesta['success'] is False else 'success',
                    'sticky': False,
                    'next': {
                        'type': 'ir.actions.client',
                        'tag': 'soft_reload',
                    },
                },
            }
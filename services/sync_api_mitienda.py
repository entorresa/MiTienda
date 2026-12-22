import time
from odoo import fields, Command
import logging
from .request_api_mitienda import RequestApiMiTienda
from odoo.exceptions import ValidationError
from datetime import timedelta
from dateutil import tz
_logger = logging.getLogger(__name__)


MINIMO_INTERVALO = 0.65
class SyncAPIMiTienda:
    def __init__(self, env, headless=False):
        self.headless = headless
        self.env = env
        self.conexion = RequestApiMiTienda(self.env)
        self.conexion_id = self.conexion.conexion_id
        self.ultima_request = None

    def espera(self):
        if self.ultima_request:
            intervalo = time.monotonic() - self.ultima_request
            if intervalo < MINIMO_INTERVALO:
                time.sleep(MINIMO_INTERVALO - intervalo)

    def sincronizar_ventas(self, fecha_inicio=fields.Date.today(), fecha_fin=fields.Date.today()):
        # Llamar a buscar_ventas con los parámetros fecha_inicio y fecha_fin
        self.ultima_request = None
        error = False
        mensaje = ''
        contador_total = 0
        contador_exito = 0
        contador_error = 0
        if not self.conexion_id:
            raise Exception('Debe establecer una conexión activa para la compañía actual')
        try:
            mensaje = "Sincronización automática de ventas iniciada" if self.headless else "Sincronización manual de ventas iniciada"
            self.registrar_bitacora_venta(mensaje=mensaje, sync_venta_logica=False)
            estado = True
            pagina = 1
            ventas_api_codes = []
            conteo_requests = 0
            while estado:
                self.espera()
                respuesta = self.conexion.buscar_ventas(fecha_inicio=fecha_inicio, fecha_fin=fecha_fin, pagina=pagina)
                conteo_requests += 1
                estado = respuesta.get('success', False)
                if not estado:
                    raise Exception(respuesta.get('error', {}).get('message', 'Error'))
                if len(respuesta['data']) > 0:
                    for data in respuesta['data']:
                        # Buscar ventas sale.order
                        obj_venta = self.env['sale.order'].search([('mitienda_code', '=', data['code'])])
                        if not obj_venta or not obj_venta.mitienda_sunat_pdf or not obj_venta.mitienda_serie or not obj_venta.mitienda_correlative or not obj_venta.mitienda_emission_date:
                            ventas_api_codes.append(data['code'])
                if not respuesta['pagination']['next'] or len(respuesta['data']) == 0 or respuesta['pagination']['total'] == 0:
                    estado = False
                pagina += 1
                self.ultima_request = time.monotonic()

            # -------------------------------
            if len(ventas_api_codes) == 0:
                raise Exception(f'No se encontraron ventas para sincronizar en el rango de fechas')
            # Cada venta puede requerir 2 consultas: la orden y su comprobante
            conteo_requests += len(ventas_api_codes) * 2
            if conteo_requests >= 5000:
                raise Exception(f'Límite de número de consultas excedido: {conteo_requests}, reduzca el rango de fechas')
            if self.headless:
                self.env['ir.cron']._notify_progress(remaining=len(ventas_api_codes), done=0)
            # Para cada code llamar a buscar_venta pasando el parámetro code
            for venta_code in ventas_api_codes:
                self.espera()
                respuesta = self.conexion.buscar_venta(code=venta_code)
                if respuesta['success'] is True and 'id' in respuesta['data'] and 'code' in respuesta['data'] and 'billing_info' in respuesta['data'] and 'customer' in respuesta['data'] and 'items' in respuesta['data']:
                    # Solo ventas con estado Aprobado (1)
                    if respuesta['data']['status'] == 1 and len(respuesta['data']['items']) > 0:
                        contador_total += 1
                        # verificar si existe cliente
                        obj_bitacora_cliente = self.env['mitienda.pe.partner'].search([
                            '|',
                            ('mitienda_doc_number', '=', respuesta['data']['billing_info']['doc_number']),
                            ('mitienda_email', '=', respuesta['data']['billing_info']['email']),
                        ], limit=1, order="id desc")
                        if self.conexion_id.sync_cliente_logica == 'cliente_predefinido':
                            obj_cliente = self.conexion_id.sync_cliente_predefinido
                        else:
                            if obj_bitacora_cliente:
                                obj_cliente = obj_bitacora_cliente.partner_id
                            else:
                                obj_cliente = self.buscar_cliente(id=respuesta['data']['customer'].get('id'), email=respuesta['data']['billing_info']['email'], doc_number=respuesta['data']['billing_info']['doc_number'])
                                if not obj_cliente:
                                    # registra nuevo cliente
                                    obj_cliente = self.env['res.partner'].create({
                                        'name': f"{respuesta['data']['billing_info']['name']} {respuesta['data']['billing_info']['last_name']}",
                                        'email': respuesta['data']['billing_info']['email'],
                                        'vat': respuesta['data']['billing_info']['doc_number'],
                                        'mitienda_id': respuesta['data']['customer'].get('id'),
                                        'mitienda_email': respuesta['data']['billing_info']['email'],
                                        'mitienda_doc_number': respuesta['data']['billing_info']['doc_number'],
                                    })
                                    # registra en bitacora de clientes
                                    obj_bitacora_cliente = self.registrar_bitacora_cliente(respuesta['data']['billing_info'], obj_cliente)
                                else:
                                    if not obj_cliente.email or not obj_cliente.vat or not obj_cliente.mitienda_id or not obj_cliente.mitienda_email or not obj_cliente.mitienda_doc_number:
                                        obj_cliente.write({
                                            'email': respuesta['data']['billing_info']['email'],
                                            'vat': respuesta['data']['billing_info']['doc_number'],
                                            'mitienda_id': respuesta['data']['customer'].get('id'),
                                            'mitienda_email': respuesta['data']['billing_info']['email'],
                                            'mitienda_doc_number': respuesta['data']['billing_info']['doc_number'],
                                        })

                        # Buscar productos de Odoo por SKU
                        skus_inexistentes = []
                        productos = []
                        for item in respuesta['data']['items']:
                            obj_producto = self.buscar_producto(id=item['id'], sku=item['sku'])
                            if not obj_producto or item['quantity'] <= 0 or item['unit_price'] < 0:
                                skus_inexistentes.append(item['sku'])
                            else:
                                productos.append({
                                    'product_id': obj_producto.id,
                                    'product_uom_qty': item['quantity'],
                                    'tax_id': [Command.clear()],
                                    'discount': 0,
                                    'price_unit': item['unit_price'],
                                })
                                # registrar bitacora
                        fecha_venta = self._fecha_mitienda_a_utc(respuesta['data']['date_created'])
                        if len(skus_inexistentes) > 0:
                            self.registrar_bitacora_venta(
                                fecha_venta=fecha_venta,
                                mensaje=f"No se pudo sincronizar la venta debido a la inexistencia de SKU: {', '.join(skus_inexistentes)}",
                                partner_id=obj_cliente.id,
                                error=True,
                                mitienda_order_code=respuesta['data']['code'],
                                mitienda_order_id=respuesta['data']['id'],
                                status=respuesta['data']['status'],
                                mitienda_partner_id=obj_bitacora_cliente.id,
                            )
                            contador_error += 1
                        else:
                            billing_info = respuesta.get('data', {}).get('billing_info', {}).get('e-billing', {})
                            pdf = billing_info.get('url_pdf', None)
                            serie = billing_info.get('serie', None)
                            correlative = billing_info.get('correlative', None)
                            emission_date = None
                            if serie and correlative:
                                emission_date = self.buscar_fecha_emision(respuesta['data']['id'])
                            obj_venta = self.buscar_venta(
                                id=respuesta['data']['id'],
                                code=respuesta['data']['code'],
                                cliente_id=obj_cliente.id,
                                productos=productos,
                                pdf=pdf,
                                serie=serie,
                                correlative=correlative,
                                emission_date=emission_date,
                                fecha_venta=fecha_venta,
                            )
                            if obj_venta:
                                # Registrar bitacora de ventas
                                self.registrar_bitacora_venta(
                                    fecha_venta=fecha_venta,
                                    mensaje=f"Venta sincronizada: {respuesta['data']['code']}",
                                    sale_order_id=obj_venta.id,
                                    partner_id=obj_venta.partner_id.id,
                                    mitienda_order_code=respuesta['data']['code'],
                                    mitienda_order_id=respuesta['data']['id'],
                                    status=respuesta['data']['status'],
                                    mitienda_partner_id=obj_bitacora_cliente.id,
                                    pdf=pdf
                                )
                                contador_exito += 1
                            else:
                                self.registrar_bitacora_venta(
                                    fecha_venta=fecha_venta,
                                    mensaje=f"No se pudo sincronizar la venta debido a error de base de datos",
                                    partner_id=obj_cliente.id,
                                    error=True,
                                    mitienda_order_code=respuesta['data']['code'],
                                    mitienda_order_id=respuesta['data']['id'],
                                    status=respuesta['data']['status'],
                                    mitienda_partner_id=obj_bitacora_cliente.id,
                                )
                                contador_error += 1
                else:
                    self.registrar_bitacora_venta(mensaje=respuesta['error']['message'], error=True)
                    contador_error += 1
                self.env['ir.cron']._notify_progress(remaining=len(ventas_api_codes), done=contador_total)
                self.ultima_request = time.monotonic()
                mensaje = f"{contador_exito} ventas registradas - {contador_error} errores - {contador_total} ventas en total"
        except Exception as e:
            time.sleep(2)
            error = True
            mensaje = str(e)
            self.registrar_bitacora_venta(
                mensaje=mensaje,
                error=True,
            )
        finally:
            time.sleep(2)
            mensaje = "Sincronización automática de ventas finalizada" if self.headless else "Sincronización manual de ventas finalizada"
            self.registrar_bitacora_venta(mensaje=mensaje, sync_venta_logica=False)
            if self.headless:
                self.env['ir.cron']._notify_progress(remaining=0, done=0, deactivate=True)
            else:
                return {
                    'type': 'ir.actions.client',
                    'tag': 'display_notification',
                    'params': {
                        'title': 'Error' if error else 'Éxito',
                        'message': mensaje,
                        'type': 'danger' if (error and contador_error == 0) else ('warning' if contador_error > 0 else 'success'),
                        'sticky': False,
                        'next': {
                            'type': 'ir.actions.client',
                            'tag': 'soft_reload',
                        },
                    },
                }

    def buscar_cliente(self, id, email, doc_number):
        domain = []
        operador = []
        if id:
            domain.append(('mitienda_id', '=', id))
        if email:
            domain.append(('mitienda_email', '=', email))
        if doc_number:
            domain.append(('mitienda_doc_number', '=', doc_number))
        if len(domain) == 3:
            operador.extend(['|', '|'])
        elif len(domain) == 2:
            operador.append('|')
        domain = operador+domain
        obj_cliente = self.env['res.partner'].search(domain, limit=1, order='id asc')
        return obj_cliente

    def buscar_producto(self, id, sku):
        domain = []
        operador = []
        if id:
            domain.append(('mitienda_id', '=', id))
        if sku:
            domain.append(('mitienda_sku', '=', sku))
        if len(domain) == 2:
            operador.append('|')
        domain = operador+domain
        obj_producto = self.env['product.product'].search(domain, limit=1, order='id asc')
        if obj_producto and not obj_producto.mitienda_id or obj_producto.mitienda_id == 0:
            obj_producto.write({
                'mitienda_id': id,
            })
        return obj_producto

    def _fecha_mitienda_a_utc(self, fecha):
        if isinstance(fecha, str):
            fecha = fields.Datetime.to_datetime(fecha).replace(tzinfo=tz.tzoffset("GMT-5",-5*3600)).astimezone(tz.UTC).replace(tzinfo=None)
        return fecha

    def buscar_fecha_emision(self, id):
        # GET /billing/documents/{id}: el id del comprobante es el id de la orden.
        # emission_date llega como YYYY-MM-DD o cadena vacía en comprobantes antiguos;
        # 404 si la orden aún no está facturada.
        self.ultima_request = time.monotonic()
        self.espera()
        respuesta = self.conexion.buscar_comprobante(id)
        fecha = respuesta.get('data', {}).get('emission_date') if respuesta.get('success') else None
        if not fecha:
            return None
        try:
            return fields.Date.to_date(fecha)
        except Exception:
            _logger.warning('Fecha de emisión inválida para la orden %s: %s', id, fecha)
            return None

    def buscar_venta(self, id, code, cliente_id, productos, pdf=None, serie=None, correlative=None, emission_date=None, fecha_venta=fields.Datetime.now()):
        #Se ejecuta en cada llamada
        fecha_venta = self._fecha_mitienda_a_utc(fecha_venta)
        domain = []
        operador = []
        if id:
            domain.append(('mitienda_id', '=', id))
        if code:
            domain.append(('mitienda_code', '=', code))
        if len(domain) == 2:
            operador.append('|')
        domain = operador+domain
        obj_venta = self.env['sale.order'].search(domain, limit=1, order='id asc')
        if not obj_venta:
            try:
                # cotizacion
                obj_venta = self.env['sale.order'].create({
                    'partner_id': cliente_id,
                    'mitienda_id': id,
                    'mitienda_code': code,
                    'mitienda_sunat_pdf': pdf,
                    'mitienda_serie': serie,
                    'mitienda_correlative': correlative,
                    'mitienda_emission_date': emission_date,
                    'order_line': [Command.create(linea) for linea in productos],
                    'date_order': fecha_venta,
                })
            except Exception as e:
                _logger.error(str(e))
                _logger.error('Error al registrar la venta: ' + code)
        if obj_venta:
            if obj_venta.state != 'cancel' and (obj_venta.mitienda_sunat_pdf is False or obj_venta.mitienda_serie is False or obj_venta.mitienda_correlative is False) and (pdf or serie or correlative):
                obj_venta.write({
                    'mitienda_sunat_pdf': pdf,
                    'mitienda_serie': serie,
                    'mitienda_correlative': correlative,
                })
            if emission_date and not obj_venta.mitienda_emission_date:
                obj_venta.write({'mitienda_emission_date': emission_date})
            if self.conexion_id.sync_venta_logica in ['venta', 'factura_borrador', 'factura_publicada']:
                # venta confirmado
                if obj_venta.state != 'sale':
                    try:
                        obj_venta.action_confirm()
                        obj_venta.write({
                            'date_order': fecha_venta,
                        })
                    except Exception as e:
                        _logger.error(str(e))
                        _logger.error('Error al confirmar venta: ' + obj_venta.name)
            if self.conexion_id.sync_venta_logica == 'factura_borrador' or self.conexion_id.sync_venta_logica == 'factura_publicada':
                # venta confirmado y crea la factura en borrador
                try:
                    fecha_factura = fecha_venta.date()
                    if obj_venta.invoice_count == 0:
                        factura = obj_venta._create_invoices()
                        if factura:
                            factura.write({
                                'mitienda_id': id,
                                'mitienda_code': code,
                                'mitienda_sunat_pdf': pdf,
                                'mitienda_serie': serie,
                                'mitienda_correlative': correlative,
                                'mitienda_emission_date': emission_date,
                                'invoice_date': fecha_factura,
                                'invoice_date_due': fecha_factura,
                            })
                    elif obj_venta.invoice_count == 1:
                        factura = obj_venta.invoice_ids[0]
                        vals = {
                            'mitienda_sunat_pdf': pdf,
                            'mitienda_serie': serie,
                            'mitienda_correlative': correlative,
                            'invoice_date': fecha_factura,
                            'invoice_date_due': fecha_factura,
                        }
                        if not factura.mitienda_sunat_pdf or not factura.mitienda_serie or not factura.mitienda_correlative:
                            if factura.state == 'posted':
                                factura.button_draft()
                            factura.write(vals)
                        # La fecha de facturación es solo informativa: no requiere pasar la factura a borrador
                        if emission_date and not factura.mitienda_emission_date:
                            factura.write({'mitienda_emission_date': emission_date})
                    if not obj_venta.mitienda_sunat_pdf or not obj_venta.mitienda_serie or not obj_venta.mitienda_correlative:
                        obj_venta.write({
                            'mitienda_sunat_pdf': pdf,
                            'mitienda_serie': serie,
                            'mitienda_correlative': correlative,
                        })

                except Exception as e:
                    _logger.error(str(e))
                    _logger.error('Error al registrar factura asociada a la venta: ' + obj_venta.name)
                if self.conexion_id.sync_venta_logica == 'factura_publicada' and factura:
                    try:
                        if factura.state == 'draft':
                            factura.action_post()
                    except Exception as e:
                        _logger.error(str(e))
                        _logger.error('Error al publicar factura asociada a la venta: ' + factura.name)
            # por else no hace nada, la venta se queda como cotizacion
        return obj_venta

    def registrar_bitacora_cliente(self, respuesta, obj_cliente):
        obj_bitacora_cliente = self.env['mitienda.pe.partner'].create({
            'conexion_id': self.conexion_id.id,
            'fecha_sincronizacion': fields.Datetime.now(),
            'company_id': self.env.company.id,
            'partner_id': obj_cliente.id,
            'mitienda_name': respuesta['name'],
            'mitienda_last_name': respuesta['last_name'],
            'mitienda_email': respuesta['email'],
            'mitienda_doc_number': respuesta['doc_number'],
        })
        return obj_bitacora_cliente

    def registrar_bitacora_venta(self, fecha_venta=None, mensaje=None, sale_order_id=None, partner_id=None, error=False, mitienda_order_code=None, mitienda_order_id=None, status=None, pdf=None, mitienda_partner_id=None, sync_venta_logica=True):
        self.env['mitienda.pe.sale.order'].create({
            'conexion_id': self.conexion_id.id,
            'fecha_sincronizacion': fields.Datetime.now(),
            'fecha_venta': self._fecha_mitienda_a_utc(fecha_venta) if fecha_venta else False,
            'mensaje': mensaje,
            'sale_order_id': sale_order_id,
            'partner_id': partner_id,
            'error': error,
            'company_id': self.env.company.id,
            'sync_cliente_logica': self.conexion_id.sync_cliente_logica,
            'sync_cliente_predefinido': self.conexion_id.sync_cliente_predefinido.id if self.conexion_id.sync_cliente_logica == 'cliente_predefinido' else None,
            'sync_venta_logica': self.conexion_id.sync_venta_logica if sync_venta_logica else None,
            'mitienda_order_code': mitienda_order_code,
            'mitienda_order_id': mitienda_order_id,
            'mitienda_order_status': str(status) if status else status,
            'mitienda_sunat_pdf': pdf,
            'mitienda_partner_id': mitienda_partner_id,
        })

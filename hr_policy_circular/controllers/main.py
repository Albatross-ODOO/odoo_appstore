# -*- coding: utf-8 -*-
import io
import time
from urllib.parse import quote

from werkzeug.exceptions import Forbidden, NotFound

from odoo import _, fields, http
from odoo.exceptions import UserError
from odoo.http import request

try:
    from odoo.http import content_disposition
except ImportError:  # pragma: no cover
    from odoo.http.stream import content_disposition

OPEN_STATES = ('pending', 'notified', 'viewed', 'overdue')
SESSION_KEY = 'hr_policy_verified'
VERIFIED_SECONDS = 2 * 3600
RESEND_SECONDS = 45


class PolicyAckController(http.Controller):
    """The personal link (/policy/ack/<token>): login, portal or one-time code, then the document."""

    # ---- helpers ----
    def _ack(self, token):
        if not token or len(token) > 128:
            return request.env['policy.acknowledgement'].sudo()
        return request.env['policy.acknowledgement'].sudo().search([('token', '=', token)], limit=1)

    def _verified(self, ack):
        data = request.session.get(SESSION_KEY) or {}
        expiry = data.get(ack.token)
        return bool(expiry) and expiry > time.time()

    def _set_verified(self, ack):
        now = time.time()
        data = {k: v for k, v in (request.session.get(SESSION_KEY) or {}).items() if v > now}
        data[ack.token] = now + VERIFIED_SECONDS
        request.session[SESSION_KEY] = data

    def _user_match(self, ack):
        user = request.env.user
        return bool(user) and not user._is_public() and ack._is_for_user(user)

    def _may_view(self, ack):
        return bool(ack) and (self._user_match(ack) or self._verified(ack))

    def _render(self, ack, step, **extra):
        user = request.env.user
        values = {
            'ack': ack or None,
            'doc': ack.document_id if ack else None,
            'company': ack.company_id if ack else request.env.company,
            'step': step,
            'error': None,
            # where a logged-in person goes after the page: the system for internal users, the portal otherwise
            'home_url': '/odoo' if user._is_internal() else ('/my/policies' if not user._is_public() else None),
        }
        values.update(extra)
        return request.render('hr_policy_circular.public_page', values)

    def _page(self, ack, error=None):
        if ack.validation_method == 'esign' and ack.sign_request_ref:
            ack._sign_sync()
        ack._mark_viewed('link')
        if ack.state == 'acknowledged':
            return self._render(ack, 'done', error=error)
        if ack.state not in OPEN_STATES or ack.document_state != 'circulation':
            return self._render(ack, 'closed', error=error)
        pdf_url = '/policy/ack/%s/pdf' % ack.token
        return self._render(ack, 'view', error=error, pdf_url=pdf_url,
                            viewer_url='/web/static/lib/pdfjs/web/viewer.html?file=%s#pagemode=none' % quote(pdf_url, safe=''),
                            sign_link='/policy/ack/%s/sign' % ack.token if ack.validation_method == 'esign' else None)

    # ---- routes ----
    @http.route('/policy/ack/<string:token>', type='http', auth='public', website=True, sitemap=False)
    def ack_entry(self, token, **kw):
        ack = self._ack(token)
        if not ack:
            return self._render(None, 'invalid')
        user = request.env.user
        if not user._is_public():
            # Logged in (internal or portal) and the link is theirs: the same clean page for everyone.
            if ack._is_for_user(user):
                return self._page(ack)
            return self._render(ack, 'wrong_user')
        if self._verified(ack):
            return self._page(ack)
        if ack.company_id.policy_secure_link:
            return self._render(ack, 'send_code', channels=ack._otp_channels())
        return request.redirect('/web/login?redirect=%s' % quote('/policy/ack/%s' % token, safe=''))

    @http.route('/policy/ack/<string:token>/code', type='http', auth='public', methods=['POST'], website=True, sitemap=False)
    def ack_send_code(self, token, channel=None, **kw):
        ack = self._ack(token)
        if not ack:
            return self._render(None, 'invalid')
        if not ack.company_id.policy_secure_link:
            return request.redirect('/policy/ack/%s' % token)
        channels = ack._otp_channels()
        by_key = {c[0]: c for c in channels}
        if channel not in by_key:
            return self._render(ack, 'send_code', channels=channels, error=_("Please choose how to receive the code."))
        last = request.env['policy.otp'].sudo().search([('acknowledgement_id', '=', ack.id)], limit=1)
        if last and (fields.Datetime.now() - last.create_date).total_seconds() < RESEND_SECONDS:
            return self._render(ack, 'enter_code', channel=channel, destination=by_key[channel][2],
                                error=_("A code was sent a moment ago. Please wait a minute before asking for another."))
        if not ack._otp_send(channel):
            return self._render(ack, 'send_code', channels=channels,
                                error=_("The code could not be sent. Please try another way or contact HR."))
        return self._render(ack, 'enter_code', channel=channel, destination=by_key[channel][2])

    @http.route('/policy/ack/<string:token>/verify', type='http', auth='public', methods=['POST'], website=True, sitemap=False)
    def ack_verify(self, token, code=None, channel=None, **kw):
        ack = self._ack(token)
        if not ack:
            return self._render(None, 'invalid')
        ok, reason = request.env['policy.otp'].sudo()._verify(ack, code)
        if ok:
            self._set_verified(ack)
            ack._log('otp', channel if channel in ('email', 'sms', 'whatsapp') else 'email', 'sent',
                     note=_("Code verified; link opened."))
            return request.redirect('/policy/ack/%s' % token)
        messages = {
            'wrong': _("That code is not right. Please check and try again."),
            'expired': _("The code has expired. Please ask for a new one."),
            'locked': _("Too many wrong attempts. Please ask for a new code."),
            'no_code': _("Please ask for a code first."),
        }
        channels = ack._otp_channels()
        if reason != 'wrong':
            return self._render(ack, 'send_code', channels=channels, error=messages[reason])
        destination = dict((c[0], c[2]) for c in channels).get(channel, '')
        return self._render(ack, 'enter_code', channel=channel, destination=destination, error=messages['wrong'])

    @http.route('/policy/ack/<string:token>/submit', type='http', auth='public', methods=['POST'], website=True, sitemap=False)
    def ack_submit(self, token, confirmed=None, comment=None, **kw):
        ack = self._ack(token)
        if not ack:
            return self._render(None, 'invalid')
        if not self._may_view(ack):
            return request.redirect('/policy/ack/%s' % token)
        if ack.validation_method == 'esign':
            return request.redirect('/policy/ack/%s/sign' % token)
        if not confirmed:
            return self._page(ack, error=_("Please tick the declaration to acknowledge the document."))
        user = request.env.user
        if self._user_match(ack):
            channel = 'web' if user._is_internal() else 'portal'
        else:
            channel = 'link'
        try:
            ack._do_acknowledge(
                comment=(comment or '').strip() or None,
                ip=request.httprequest.remote_addr,
                user_agent=request.httprequest.user_agent.string if request.httprequest.user_agent else None,
                channel=channel, ack_user=None if user._is_public() else user)
        except UserError as err:
            return self._page(ack, error=str(err))
        return self._render(ack, 'done')

    @http.route('/policy/ack/<string:token>/pdf', type='http', auth='public', website=True, sitemap=False)
    def ack_pdf(self, token, download=None, **kw):
        ack = self._ack(token)
        if not self._may_view(ack):
            raise NotFound()
        doc = ack.document_id
        if not doc.pdf_file:
            raise NotFound()
        stream = request.env['ir.binary']._get_stream_from(
            doc, 'pdf_file', filename=doc.pdf_filename or ('%s.pdf' % doc.name.replace('/', '-')),
            mimetype='application/pdf')
        return stream.get_response(as_attachment=bool(download))

    @http.route('/policy/ack/<string:token>/file/<int:attachment_id>', type='http', auth='public', website=True, sitemap=False)
    def ack_file(self, token, attachment_id, **kw):
        ack = self._ack(token)
        if not self._may_view(ack):
            raise NotFound()
        allowed = ack.document_id.annex_ids | ack.signed_attachment_ids | ack.signed_document_id
        attachment = request.env['ir.attachment'].sudo().browse(attachment_id).exists()
        if not attachment or attachment not in allowed:
            raise NotFound()
        stream = request.env['ir.binary']._get_stream_from(attachment)
        return stream.get_response(as_attachment=True)

    @http.route('/policy/ack/<string:token>/sign', type='http', auth='public', website=True, sitemap=False)
    def ack_sign(self, token, **kw):
        ack = self._ack(token)
        if not ack:
            return self._render(None, 'invalid')
        if not self._may_view(ack):
            return request.redirect('/policy/ack/%s' % token)
        if ack.validation_method != 'esign' or ack.state not in OPEN_STATES or ack.document_state != 'circulation':
            return request.redirect('/policy/ack/%s' % token)
        link = ack._sign_link(create=True)
        if not link:
            return self._page(ack, error=ack.sign_error or _("The signature request could not be prepared. Please contact HR."))
        ack._mark_viewed('link')
        return request.redirect(link)

    # ---- HR: register as Excel ----
    @http.route('/policy/document/<int:document_id>/register.xlsx', type='http', auth='user', sitemap=False)
    def register_xlsx(self, document_id, **kw):
        if not request.env.user.has_group('hr_policy_circular.group_policy_officer'):
            raise Forbidden()
        doc = request.env['policy.document'].browse(document_id).exists()
        if not doc:
            raise NotFound()
        doc.check_access('read')
        data = self._build_register_xlsx(doc)
        filename = 'Acknowledgement Register - %s.xlsx' % (doc.name or '').replace('/', '-')
        return request.make_response(data, headers=[
            ('Content-Type', 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet'),
            ('Content-Disposition', content_disposition(filename)),
        ])

    def _build_register_xlsx(self, doc):
        import xlsxwriter
        env = request.env
        states = dict(env['policy.acknowledgement']._fields['state']._description_selection(env))
        channels = dict(env['policy.acknowledgement']._fields['ack_channel']._description_selection(env))
        methods = dict(doc._fields['validation_method']._description_selection(env))
        output = io.BytesIO()
        book = xlsxwriter.Workbook(output, {'in_memory': True})
        bold = book.add_format({'bold': True})
        head = book.add_format({'bold': True, 'bg_color': '#E6F4EE', 'border': 1})
        cell = book.add_format({'border': 1})
        dt = book.add_format({'border': 1, 'num_format': 'dd mmm yyyy hh:mm'})
        sheet = book.add_worksheet('Register')
        sheet.set_column(0, 0, 5)
        sheet.set_column(1, 5, 22)
        sheet.set_column(6, 12, 20)
        rows = [
            ('Document', '%s - %s' % (doc.name, doc.title)),
            ('Type', doc.type_id.name or ''),
            ('Version', doc.version or ''),
            ('Status', dict(doc._fields['state']._description_selection(env)).get(doc.state, '')),
            ('Validation method', methods.get(doc.validation_method, '')),
            ('Effective date', str(doc.effective_date or '')),
            ('Approved by', '%s %s' % (doc.approved_by or '', ('on %s' % doc.approval_date) if doc.approval_date else '')),
            ('Circulated on', doc._register_dt_text(doc.circulated_on, '')),
            ('Due date', str(doc.due_date or '')),
            ('Closed on', doc._register_dt_text(doc.closed_on, '')),
            ('Closure reason', doc.close_reason or ''),
            ('File fingerprint', doc.pdf_checksum or ''),
            ('Time zone of all times', doc._register_tz()),
            ('Declaration', doc.declaration_text or ''),
            ('Requests / Acknowledged / Exempted / Pending / Not acknowledged',
             '%s / %s / %s / %s / %s' % (doc.ack_total, doc.ack_done, doc.ack_exempt, doc.ack_pending, doc.ack_not_done)),
        ]
        for i, (label, value) in enumerate(rows):
            sheet.write(i, 0, label, bold)
            sheet.write(i, 2, value)
        start = len(rows) + 2
        headers = ['#', 'Employee', 'Department', 'Designation', 'Work location', 'Reporting manager', 'Status',
                   'Due date', 'Acknowledged on', 'Via', 'Login', 'Network address', 'Device', 'File fingerprint',
                   'Reminders', 'Notified on', 'Viewed on', 'Exemption / closure note', 'Comment', 'Signed copy']
        for col, title in enumerate(headers):
            sheet.write(start, col, title, head)
        acks = doc.ack_ids.sorted(key=lambda a: (a.department_id.name or '', a.employee_id.name or ''))
        for n, ack in enumerate(acks, start=1):
            r = start + n
            values = [
                n, ack.employee_id.name, ack.department_id.name or '', ack.job_id.name or '',
                ack.work_location_id.name or '', ack.manager_id.name or '', states.get(ack.state, ''),
                str(ack.due_date or ''), doc._register_local(ack.acknowledged_on), channels.get(ack.ack_channel, ''),
                ack.ack_user_id.login or '', ack.ack_ip or '', ack.ack_user_agent or '', ack.ack_file_checksum or '',
                ack.reminder_count, doc._register_local(ack.notified_on), doc._register_local(ack.viewed_on),
                ack.exempt_reason or ack.closure_note or '', ack.ack_comment or '', ack.signed_document_id.name or '',
            ]
            for col, value in enumerate(values):
                if value is False or value is None:
                    sheet.write_blank(r, col, None, cell)
                elif hasattr(value, 'strftime'):
                    sheet.write_datetime(r, col, value, dt)
                else:
                    sheet.write(r, col, value, cell)
        log = book.add_worksheet('Delivery log')
        log.set_column(0, 6, 22)
        for col, title in enumerate(['When', 'Employee', 'Kind', 'Channel', 'Recipient', 'Result', 'Note']):
            log.write(0, col, title, head)
        kinds = dict(env['policy.notification.log']._fields['kind']._description_selection(env))
        chans = dict(env['policy.notification.log']._fields['channel']._description_selection(env))
        results = dict(env['policy.notification.log']._fields['state']._description_selection(env))
        for r, line in enumerate(doc.log_ids.sorted('create_date'), start=1):
            log.write_datetime(r, 0, doc._register_local(line.create_date), dt)
            for col, value in enumerate([line.employee_id.name, kinds.get(line.kind, ''), chans.get(line.channel, ''),
                                         line.recipient or '', results.get(line.state, ''), line.note or ''], start=1):
                log.write(r, col, value, cell)
        book.close()
        return output.getvalue()

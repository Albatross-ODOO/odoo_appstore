# -*- coding: utf-8 -*-
import logging
import secrets
from collections import defaultdict
from datetime import timedelta

import pytz
from markupsafe import Markup

from odoo import _, api, fields, models
from odoo.exceptions import AccessError, UserError
from odoo.fields import Command, Domain
from odoo.tools import email_normalize, format_date

from .policy_document import DONE_ACK_STATES, OPEN_ACK_STATES

_logger = logging.getLogger(__name__)

# The request and its proof are written by the app's own steps only. By hand, HR may move the due date of an
# open request (and use the chatter); everything below is refused.
PROTECTED_ACK_FIELDS = {
    'document_id', 'employee_id', 'company_id', 'partner_id', 'user_id', 'employee_name',
    'department_id', 'job_id', 'work_location_id', 'manager_id',
    'document_title', 'document_type_id', 'document_state', 'validation_method', 'declaration_text', 'pdf_file', 'pdf_filename',
    'state', 'token', 'notified_on', 'viewed_on', 'acknowledged_on', 'ack_user_id', 'ack_channel', 'ack_ip', 'ack_user_agent',
    'ack_file_checksum', 'ack_declaration_text', 'ack_comment',
    'sign_request_ref', 'sign_request_item_ref', 'sign_error', 'signed_document_id', 'signed_attachment_ids',
    'reminder_count', 'last_reminder_on', 'escalated_on', 'escalation_count',
    'exempt_reason', 'exempted_by_id', 'closure_note', 'log_ids',
}

KIND_LABELS = {
    'initial': 'Request',
    'reminder': 'Reminder',
    'escalation': 'Escalation',
    'otp': 'Verification code',
}


class PolicyAcknowledgement(models.Model):
    """One acknowledgement request: one employee, one document. Never deleted."""
    _name = 'policy.acknowledgement'
    _description = 'Policy Acknowledgement'
    _inherit = ['mail.thread', 'mail.activity.mixin', 'portal.mixin']
    _order = 'due_date, id'
    _rec_name = 'display_name'

    document_id = fields.Many2one('policy.document', required=True, index=True, ondelete='cascade')
    employee_id = fields.Many2one('hr.employee', required=True, index=True, ondelete='restrict')
    company_id = fields.Many2one(related='document_id.company_id', store=True, index=True)
    partner_id = fields.Many2one('res.partner', compute='_compute_partner_id', store=True, index=True,
                                 string='Contact', help="Login partner or work contact of the employee; "
                                                        "portal access is matched on it.")
    user_id = fields.Many2one(related='employee_id.user_id', string='Login')
    # snapshots at creation (reporting keeps the department of the time)
    department_id = fields.Many2one('hr.department', string='Department', readonly=True)
    job_id = fields.Many2one('hr.job', string='Designation', readonly=True)
    work_location_id = fields.Many2one('hr.work.location', string='Work Location', readonly=True)
    manager_id = fields.Many2one('hr.employee', string='Reporting Manager', readonly=True)

    # document facts for lists, templates and WhatsApp variables
    document_title = fields.Char(related='document_id.title', store=True)
    document_type_id = fields.Many2one(related='document_id.type_id', store=True)
    document_state = fields.Selection(related='document_id.state', store=True, string='Document Status')
    validation_method = fields.Selection(related='document_id.validation_method', store=True)
    declaration_text = fields.Text(related='document_id.declaration_text')
    pdf_file = fields.Binary(related='document_id.pdf_file')
    pdf_filename = fields.Char(related='document_id.pdf_filename')
    employee_name = fields.Char(related='employee_id.name')
    employee_phone = fields.Char(compute='_compute_contact_fields')
    employee_email = fields.Char(compute='_compute_contact_fields')
    due_date_text = fields.Char(compute='_compute_due_date_text')
    ack_url = fields.Char(compute='_compute_ack_url', compute_sudo=True, string='Personal Link')

    state = fields.Selection([
        ('pending', 'Pending'),
        ('notified', 'Notified'),
        ('viewed', 'Viewed'),
        ('overdue', 'Overdue'),
        ('acknowledged', 'Acknowledged'),
        ('exempted', 'Exempted'),
        ('not_acknowledged', 'Not Acknowledged at Closure'),
    ], default='pending', required=True, index=True, tracking=True, copy=False)
    due_date = fields.Date(index=True)
    token = fields.Char(default=lambda self: secrets.token_urlsafe(32), required=True, copy=False, index=True)

    notified_on = fields.Datetime(readonly=True, copy=False)
    viewed_on = fields.Datetime(readonly=True, copy=False)
    acknowledged_on = fields.Datetime(readonly=True, copy=False, tracking=True)
    acknowledged_on_text = fields.Char(compute='_compute_acknowledged_on_text',
                                       help="Acknowledgement time in the employee's own time zone, else the company's.")
    ack_user_id = fields.Many2one('res.users', string='Acknowledged By (login)', readonly=True, copy=False)
    ack_channel = fields.Selection([
        ('web', 'Inside the system'),
        ('portal', 'Portal page'),
        ('link', 'Secure link'),
        ('sign', 'E-signature'),
    ], string='Acknowledged Via', readonly=True, copy=False)
    ack_ip = fields.Char(string='Network Address', readonly=True, copy=False)
    ack_user_agent = fields.Char(string='Device', readonly=True, copy=False)
    ack_file_checksum = fields.Char(string='File Fingerprint at Acknowledgement', readonly=True, copy=False)
    ack_declaration_text = fields.Text(string='Declaration Accepted', readonly=True, copy=False)
    ack_comment = fields.Text(string='Employee Comment', readonly=True, copy=False)

    # e-signature (Sign app, Enterprise)
    sign_request_ref = fields.Integer(string='Sign Request Id', readonly=True, copy=False)
    sign_request_item_ref = fields.Integer(string='Sign Request Item Id', readonly=True, copy=False)
    sign_error = fields.Char(readonly=True, copy=False)
    signed_document_id = fields.Many2one('ir.attachment', string='Signed Copy', readonly=True, copy=False)
    signed_attachment_ids = fields.Many2many('ir.attachment', 'policy_ack_signed_attachment_rel', 'ack_id',
                                             'attachment_id', string='Signed Documents', readonly=True, copy=False)

    # follow-up
    reminder_count = fields.Integer(readonly=True, copy=False)
    last_reminder_on = fields.Datetime(readonly=True, copy=False)
    escalated_on = fields.Datetime(readonly=True, copy=False)
    escalation_count = fields.Integer(readonly=True, copy=False)
    exempt_reason = fields.Text(readonly=True, copy=False)
    exempted_by_id = fields.Many2one('res.users', readonly=True, copy=False)
    closure_note = fields.Text(readonly=True, copy=False)
    log_ids = fields.One2many('policy.notification.log', 'acknowledgement_id', string='Delivery Log')
    log_count = fields.Integer(compute='_compute_log_count')

    # helpers for views
    is_in_my_team = fields.Boolean(compute='_compute_is_in_my_team', search='_search_is_in_my_team',
                                   string='In My Team', help="Requests of the employees who report to me, directly or indirectly.")
    is_mine = fields.Boolean(compute='_compute_is_mine')
    is_hr = fields.Boolean(compute='_compute_is_mine')
    can_acknowledge = fields.Boolean(compute='_compute_is_mine')
    can_sign = fields.Boolean(compute='_compute_is_mine')

    _employee_document_uniq = models.Constraint(
        'unique (document_id, employee_id)', 'An employee has one acknowledgement request per document.')

    # ------------------------------------------------------------------
    # computes
    # ------------------------------------------------------------------
    @api.depends('employee_id.user_id.partner_id', 'employee_id.work_contact_id')
    def _compute_partner_id(self):
        for ack in self:
            emp = ack.employee_id.sudo()
            ack.partner_id = emp.user_id.partner_id or emp.work_contact_id

    @api.depends('employee_id.mobile_phone', 'employee_id.work_phone', 'employee_id.work_email', 'partner_id')
    def _compute_contact_fields(self):
        for ack in self:
            emp = ack.employee_id.sudo()
            partner = ack.partner_id.sudo()
            ack.employee_phone = emp.mobile_phone or emp.work_phone or partner.phone or False
            ack.employee_email = emp.work_email or partner.email or False

    @api.depends('due_date')
    def _compute_due_date_text(self):
        for ack in self:
            ack.due_date_text = format_date(self.env, ack.due_date, date_format='d MMM yyyy') if ack.due_date else '-'

    @api.depends('acknowledged_on')
    def _compute_acknowledged_on_text(self):
        for ack in self:
            if not ack.acknowledged_on:
                ack.acknowledged_on_text = False
                continue
            employee = ack.employee_id.sudo()
            # the person's own setting first; employee records default to UTC, so the company's zone comes next
            tz_name = employee.user_id.tz or ack.company_id.partner_id.tz or employee.tz or 'UTC'
            local = ack.acknowledged_on.replace(tzinfo=pytz.utc).astimezone(pytz.timezone(tz_name))
            ack.acknowledged_on_text = '%s (%s)' % (local.strftime('%d %b %Y, %H:%M'), tz_name)

    @api.depends('token')
    def _compute_ack_url(self):
        base_url = self.env['ir.config_parameter'].sudo().get_param('web.base.url', '')
        for ack in self:
            ack.ack_url = '%s/policy/ack/%s' % (base_url, ack.token)

    def _compute_log_count(self):
        for ack in self:
            ack.log_count = len(ack.log_ids)

    def _team_domain(self):
        """Direct and indirect reports of the current user, never the user's own requests."""
        managers = self.env['hr.employee'].sudo().search([('user_id', '=', self.env.user.id)])
        if not managers:
            return Domain.FALSE
        return Domain('employee_id', 'child_of', managers.ids) & Domain('employee_id.user_id', '!=', self.env.user.id)

    @api.depends_context('uid')
    @api.depends('employee_id')
    def _compute_is_in_my_team(self):
        team = self.sudo().search(Domain('id', 'in', self.ids) & self._team_domain()) if self else self
        for ack in self:
            ack.is_in_my_team = ack in team

    def _search_is_in_my_team(self, operator, value):
        if operator not in ('=', '!=') or not isinstance(value, bool):
            raise NotImplementedError()
        domain = self._team_domain()
        return domain if (operator == '=') == value else ~domain

    @api.depends_context('uid')
    @api.depends('employee_id', 'partner_id', 'state', 'validation_method', 'sign_request_ref')
    def _compute_is_mine(self):
        user = self.env.user
        is_hr = user.has_group('hr_policy_circular.group_policy_officer')
        for ack in self:
            mine = ack._is_for_user(user)
            ack.is_mine = mine
            ack.is_hr = is_hr
            open_ = ack.state in OPEN_ACK_STATES and ack.document_state == 'circulation'
            ack.can_acknowledge = mine and open_ and ack.validation_method == 'tick'
            ack.can_sign = mine and open_ and ack.validation_method == 'esign'

    @api.depends('document_id.title', 'employee_id.name')
    def _compute_display_name(self):
        for ack in self:
            ack.display_name = '%s - %s' % (ack.document_id.title or '', ack.employee_id.name or '')

    def _compute_access_url(self):
        super()._compute_access_url()
        for ack in self:
            ack.access_url = '/my/policies/%s' % ack.id

    # ------------------------------------------------------------------
    # identity helpers
    # ------------------------------------------------------------------
    def _is_for_user(self, user):
        self.ensure_one()
        if not user or user._is_public():
            return False
        emp = self.employee_id.sudo()
        if emp.user_id and emp.user_id == user:
            return True
        partner = user.partner_id
        return bool(partner) and partner in (emp.work_contact_id | emp.user_id.partner_id | self.partner_id.sudo())

    def _check_mine(self):
        for ack in self:
            if not ack._is_for_user(self.env.user):
                raise AccessError(_("This acknowledgement request belongs to another employee."))

    def _ensure_partner(self):
        """Partner to address messages and signature requests to; creates the work contact when missing."""
        self.ensure_one()
        emp = self.employee_id.sudo()
        if emp.user_id:
            return emp.user_id.partner_id
        if not emp.work_contact_id:
            emp._create_work_contacts()
        if emp.work_contact_id and not emp.work_contact_id.email and emp.work_email:
            emp.work_contact_id.email = emp.work_email
        self.sudo()._compute_partner_id()
        return emp.work_contact_id

    # ------------------------------------------------------------------
    # installed-app detection (never a hard dependency)
    # ------------------------------------------------------------------
    @api.model
    def _whatsapp_installed(self):
        return 'whatsapp.composer' in self.env and 'whatsapp.template' in self.env

    @api.model
    def _sms_installed(self):
        return 'sms.sms' in self.env

    @api.model
    def _sign_installed(self):
        return 'sign.request' in self.env and 'sign.template' in self.env and 'sign.item' in self.env

    # ------------------------------------------------------------------
    # CRUD guards
    # ------------------------------------------------------------------
    @api.model_create_multi
    def create(self, vals_list):
        if not self.env.su:
            raise AccessError(_("Acknowledgement requests are created by circulating a document, not by hand."))
        return super().create(vals_list)

    def write(self, vals):
        if not self.env.su:
            if PROTECTED_ACK_FIELDS & set(vals):
                raise AccessError(_("The status and the proof of an acknowledgement are recorded by the system. "
                                    "They cannot be written by hand."))
            if 'due_date' in vals and any(ack.state not in OPEN_ACK_STATES for ack in self):
                raise UserError(_("The due date can be changed only while the request is still open."))
        return super().write(vals)

    def unlink(self):
        # a context key sent with a request is not enough: only the system itself may delete, and it never does
        if not (self.env.su and self.env.context.get('policy_force_unlink')):
            raise UserError(_("Acknowledgement requests are kept for audit and cannot be deleted. "
                              "Exempt the employee with a reason instead."))
        return super().unlink()

    # ------------------------------------------------------------------
    # employee actions
    # ------------------------------------------------------------------
    def _mark_viewed(self, channel):
        for ack in self.sudo():
            vals = {}
            if not ack.viewed_on:
                vals['viewed_on'] = fields.Datetime.now()
            if ack.state in ('pending', 'notified'):
                vals['state'] = 'viewed'
            if vals:
                ack.write(vals)

    def action_open_acknowledge_wizard(self):
        self.ensure_one()
        self._check_mine()
        if self.validation_method != 'tick':
            return self.action_open_sign()
        if self.state not in OPEN_ACK_STATES or self.document_state != 'circulation':
            raise UserError(_("This request is no longer open."))
        self._mark_viewed('web')
        return {
            'type': 'ir.actions.act_window',
            'name': _('Acknowledge: %s', self.document_id.title),
            'res_model': 'policy.acknowledge.wizard',
            'view_mode': 'form',
            'target': 'new',
            'context': {'default_acknowledgement_id': self.id},
        }

    def _do_acknowledge(self, comment=None, ip=None, user_agent=None, channel='web', ack_user=None):
        """The declaration tick. Caller has checked identity; runs with sudo for the write."""
        self.ensure_one()
        if self.validation_method != 'tick':
            raise UserError(_("This document is acknowledged by e-signature."))
        if self.state not in OPEN_ACK_STATES or self.document_state != 'circulation':
            raise UserError(_("This request is no longer open."))
        if ack_user is None and not self.env.user._is_public():
            ack_user = self.env.user
        self._mark_acknowledged(when=fields.Datetime.now(), ip=ip, user_agent=user_agent, channel=channel,
                                ack_user=ack_user, comment=comment)
        return True

    def _mark_acknowledged(self, when, ip=None, user_agent=None, channel='web', ack_user=None, comment=None,
                           signed_attachments=None, signed_document=None):
        self.ensure_one()
        doc = self.document_id.sudo()
        vals = {
            'state': 'acknowledged',
            'acknowledged_on': when,
            'ack_user_id': ack_user.id if ack_user else False,
            'ack_channel': channel,
            'ack_ip': (ip or '')[:64] or False,
            'ack_user_agent': (user_agent or '')[:250] or False,
            'ack_file_checksum': doc.pdf_checksum,
            'ack_declaration_text': doc.declaration_text,
            'ack_comment': comment or False,
        }
        if signed_attachments:
            vals['signed_attachment_ids'] = [Command.set(signed_attachments.ids)]
        if signed_document:
            vals['signed_document_id'] = signed_document.id
        self.sudo().write(vals)
        self.sudo().activity_unlink(['mail.mail_activity_data_todo'])
        body = _("Acknowledged by %(name)s on %(when)s via %(channel)s.", name=self.employee_id.name,
                 when=format_date(self.env, when, date_format='d MMM yyyy'),
                 channel=dict(self._fields['ack_channel']._description_selection(self.env)).get(channel, channel))
        if comment:
            body += ' ' + _("Comment: %s", comment)
        # the comment stays on the request (the employee, the reporting manager and HR read it there, and it is in
        # the register); the document's own notes are open to every recipient, so it is not repeated there
        self.sudo().message_post(body=body)

    def action_open_sign(self):
        self.ensure_one()
        self._check_mine()
        if self.validation_method != 'esign':
            return self.action_open_acknowledge_wizard()
        if self.state not in OPEN_ACK_STATES or self.document_state != 'circulation':
            raise UserError(_("This request is no longer open."))
        self._mark_viewed('web')
        link = self.sudo()._sign_link(create=True)
        if not link:
            raise UserError(self.sign_error or _("The signature request could not be prepared. Please contact HR."))
        return {'type': 'ir.actions.act_url', 'url': link, 'target': 'self'}

    def action_view_my_document(self):
        self.ensure_one()
        return {
            'type': 'ir.actions.act_window',
            'res_model': 'policy.acknowledgement',
            'res_id': self.id,
            'view_mode': 'form',
            'target': 'current',
        }

    # ------------------------------------------------------------------
    # HR actions
    # ------------------------------------------------------------------
    def action_remind(self):
        # HR reminds anyone; a Reporting Manager reminds only the employees who report to them (My Team)
        if not self.env.user.has_group('hr_policy_circular.group_policy_officer') and self.filtered(lambda a: not a.is_in_my_team):
            raise AccessError(_("You can remind only the employees who report to you."))
        acks = self.filtered(lambda a: a.state in OPEN_ACK_STATES and a.document_state == 'circulation')
        if not acks:
            raise UserError(_("Nothing to remind: the selected requests are not open."))
        acks._notify('reminder', manual=True)
        return self.env['policy.document']._notify_user(_("Reminders sent"), _("%s employee(s) reminded.", len(acks)))

    def action_open_exempt_wizard(self):
        acks = self.filtered(lambda a: a.state in OPEN_ACK_STATES)
        if not acks:
            raise UserError(_("Only open requests can be exempted."))
        return {
            'type': 'ir.actions.act_window',
            'name': _('Exempt %s employee(s)', len(acks)),
            'res_model': 'policy.exempt.wizard',
            'view_mode': 'form',
            'target': 'new',
            'context': {'default_acknowledgement_ids': [Command.set(acks.ids)]},
        }

    def _do_exempt(self, reason):
        for ack in self:
            if ack.state not in OPEN_ACK_STATES:
                continue
            ack._sign_cancel()
            ack.sudo().write({'state': 'exempted', 'exempt_reason': reason, 'exempted_by_id': self.env.user.id})
            ack.sudo().activity_unlink(['mail.mail_activity_data_todo'])
            ack.sudo().message_post(body=_("Exempted by %(user)s: %(reason)s", user=self.env.user.name, reason=reason))

    def action_reinstate(self):
        """Undo an exemption while the document is still in circulation."""
        for ack in self:
            if ack.state != 'exempted' or ack.document_state != 'circulation':
                raise UserError(_("Only an exempted request of a document in circulation can be reinstated."))
            today = fields.Date.context_today(self)
            ack.sudo().write({
                'state': 'overdue' if ack.due_date and ack.due_date < today else 'pending',
                'exempt_reason': False, 'exempted_by_id': False,
            })
            if ack.validation_method == 'esign':
                ack._sign_create_request()
            ack.sudo().message_post(body=_("Exemption removed by %s.", self.env.user.name))

    def action_create_sign_request(self):
        self._sign_create_request()
        created = self.filtered('sign_request_ref')
        if created:
            created._notify('initial')
        return True

    def action_view_logs(self):
        self.ensure_one()
        return {
            'type': 'ir.actions.act_window',
            'name': _('Delivery log'),
            'res_model': 'policy.notification.log',
            'view_mode': 'list',
            'domain': [('acknowledgement_id', '=', self.id)],
            'target': 'current',
        }

    # ------------------------------------------------------------------
    # portal logins (step 4: employees without a login)
    # ------------------------------------------------------------------
    def _create_portal_logins(self):
        created = skipped = 0
        Wizard = self.env['portal.wizard'].sudo()
        for ack in self:
            emp = ack.employee_id.sudo()
            if emp.user_id:
                skipped += 1
                continue
            partner = ack._ensure_partner()
            if not partner or not email_normalize(partner.email or ''):
                skipped += 1
                continue
            if partner.user_ids:
                skipped += 1
                continue
            try:
                with self.env.cr.savepoint():
                    wizard = Wizard.with_company(ack.company_id).create({'partner_ids': [Command.set([partner.id])]})
                    for line in wizard.user_ids:
                        if line.email_state == 'ok' and not line.user_id:
                            line.action_grant_access()
                            created += 1
                        else:
                            skipped += 1
            except Exception as err:  # keep going for the others
                _logger.warning("Portal login for %s failed: %s", emp.name, err)
                ack._log('login', 'email', 'failed', partner.email, str(err)[:250])
                skipped += 1
        return created, skipped

    # ------------------------------------------------------------------
    # notifications (step 4 and 6)
    # ------------------------------------------------------------------
    def _log(self, kind, channel, state, recipient=None, note=None, mail_id=None, wa_message_ref=None, sms_ref=None):
        self.ensure_one()
        return self.env['policy.notification.log'].sudo().create({
            'acknowledgement_id': self.id,
            'kind': kind,
            'channel': channel,
            'state': state,
            'recipient': recipient or False,
            'note': (note or '')[:250] or False,
            'mail_id': mail_id or False,
            'wa_message_ref': wa_message_ref or 0,
            'sms_ref': sms_ref or 0,
        })

    def _notify(self, kind, manual=False):
        """Send the request (kind=initial) or a reminder through every channel switched on for the company."""
        now = fields.Datetime.now()
        for ack in self.sudo():
            if ack.state not in OPEN_ACK_STATES or ack.document_state != 'circulation':
                continue
            if ack.validation_method == 'esign' and not ack.sign_request_ref:
                ack._sign_create_request()
            company = ack.company_id
            sent = False
            if company.policy_channel_email:
                sent |= ack._send_email(kind)
            if company.policy_channel_whatsapp and self._whatsapp_installed():
                sent |= ack._send_whatsapp(kind)
            if company.policy_channel_sms and self._sms_installed():
                sent |= ack._send_sms(kind)
            ack._send_inapp(kind)
            vals = {}
            if sent and not ack.notified_on:
                vals['notified_on'] = now
            if sent and ack.state == 'pending':
                vals['state'] = 'notified'
            if kind == 'reminder':
                vals.update({'reminder_count': ack.reminder_count + 1, 'last_reminder_on': now})
            if vals:
                ack.write(vals)
        return True

    def _template_for(self, kind):
        xmlid = {
            'initial': 'hr_policy_circular.mail_template_policy_request',
            'reminder': 'hr_policy_circular.mail_template_policy_reminder',
            'otp': 'hr_policy_circular.mail_template_policy_code',
        }.get(kind, 'hr_policy_circular.mail_template_policy_request')
        return self.env.ref(xmlid, raise_if_not_found=False)

    def _send_email(self, kind, code=None):
        self.ensure_one()
        email = email_normalize(self.employee_email or '')
        if not email:
            self._log(kind, 'email', 'skipped', note=_("No email address on the employee."))
            return False
        template = self._template_for(kind)
        if not template:
            self._log(kind, 'email', 'failed', email, _("Email template missing."))
            return False
        try:
            with self.env.cr.savepoint():
                values = {'email_to': email, 'recipient_ids': []}
                if code:
                    # a code mail is not linked to the request, so the code never shows in its chatter
                    values.update(model=False, res_id=False)
                mail_id = template.sudo().with_context(policy_code=code).send_mail(
                    self.id, force_send=bool(code), email_values=values)
        except Exception as err:
            _logger.warning("Policy %s email failed for %s: %s", kind, self.display_name, err)
            self._log(kind, 'email', 'failed', email, str(err))
            return False
        # a code mail is deleted once sent (auto delete): log it without the link to the removed mail
        mail = self.env['mail.mail'].sudo().browse(mail_id).exists() if mail_id else False
        self._log(kind, 'email', 'sent', email, mail_id=mail.id if mail else False)
        return True

    def _send_sms(self, kind, code=None):
        self.ensure_one()
        phone = (self.employee_phone or '').strip()
        if not phone:
            self._log(kind, 'sms', 'skipped', note=_("No mobile number on the employee."))
            return False
        body = self._short_text(kind, code)
        try:
            with self.env.cr.savepoint():
                sms = self.env['sms.sms'].sudo().create({'number': phone, 'body': body, 'partner_id': self.partner_id.id})
                sms.send(unlink_sent=False, raise_exception=False)
                if sms.exists() and sms.state == 'error':
                    self._log(kind, 'sms', 'failed', phone, sms.failure_type or _("SMS error"), sms_ref=sms.id)
                    return False
        except Exception as err:
            _logger.warning("Policy %s SMS failed for %s: %s", kind, self.display_name, err)
            self._log(kind, 'sms', 'failed', phone, str(err))
            return False
        self._log(kind, 'sms', 'sent', phone, sms_ref=sms.id if sms.exists() else 0)
        return True

    def _short_text(self, kind, code=None):
        self.ensure_one()
        if kind == 'otp':
            return _("%(company)s: your code to open the document is %(code)s (valid %(minutes)s minutes).",
                     company=self.company_id.name, code=code, minutes=self.company_id.policy_otp_minutes or 10)
        lead = _("Reminder: ") if kind == 'reminder' else ''
        return _("%(lead)s%(company)s: please read and acknowledge \"%(title)s\" by %(due)s: %(link)s",
                 lead=lead, company=self.company_id.name, title=self.document_title, due=self.due_date_text,
                 link=self.ack_url)

    def _send_inapp(self, kind):
        """Activity for employees with a login, plus an inbox note for users who read notifications there."""
        self.ensure_one()
        emp_user = self.employee_id.sudo().user_id
        if not emp_user or not emp_user.active or emp_user._is_public():
            return False
        if kind == 'initial':
            if not self.activity_ids.filtered(lambda a: a.user_id == emp_user):
                self.sudo().activity_schedule(
                    'mail.mail_activity_data_todo', date_deadline=self.due_date, user_id=emp_user.id,
                    summary=_("Acknowledge: %s", self.document_title),
                    note=_("Please read the document and acknowledge it before %s.", self.due_date_text))
        if emp_user.notification_type == 'inbox':
            self.sudo().message_notify(
                partner_ids=emp_user.partner_id.ids,
                subject=_("%(what)s: %(title)s", what=_(KIND_LABELS.get(kind, 'Request')), title=self.document_title),
                body=self._short_text(kind),
                model=self._name, res_id=self.id,
            )
        return True

    # ---- WhatsApp (Enterprise WhatsApp app, detected at runtime) ----
    @api.model
    def _wa_template_vals(self, kind):
        model = self.env['ir.model']._get_id('policy.acknowledgement')
        if kind == 'otp':
            return {
                'name': 'Policy Document Code',
                'template_name': 'policy_document_code',
                'model_id': model,
                'lang_code': 'en',
                'template_type': 'utility',
                'status': 'draft',
                'header_type': 'none',
                'use_default_recipient': False,
                'phone_field': 'employee_phone',
                'body': "Your code to open the document is *{{1}}*. It is valid for {{2}} minutes.\n\n"
                        "If you did not request it, please ignore this message.",
                'variable_ids': [
                    (5, 0, 0),
                    (0, 0, {'name': '{{1}}', 'line_type': 'body', 'field_type': 'free_text', 'demo_value': '123456'}),
                    (0, 0, {'name': '{{2}}', 'line_type': 'body', 'field_type': 'free_text', 'demo_value': '10'}),
                ],
            }
        reminder = kind == 'reminder'
        return {
            'name': 'Policy Acknowledgement Reminder' if reminder else 'Policy Acknowledgement Request',
            'template_name': 'policy_ack_reminder' if reminder else 'policy_ack_request',
            'model_id': model,
            'lang_code': 'en',
            'template_type': 'utility',
            'status': 'draft',
            'header_type': 'text',
            'header_text': 'Reminder: document to acknowledge' if reminder else 'Document to acknowledge',
            'use_default_recipient': False,
            'phone_field': 'employee_phone',
            'body': ("Dear {{1}},\n\nThis is a reminder to read and acknowledge *{{2}}* by {{3}}.\n\n"
                     "Open your personal link: {{4}}\n\nThank you." if reminder else
                     "Dear {{1}},\n\nPlease read and acknowledge *{{2}}* by {{3}}.\n\n"
                     "Open your personal link: {{4}}\n\nThank you."),
            'variable_ids': [
                (5, 0, 0),
                (0, 0, {'name': '{{1}}', 'line_type': 'body', 'field_type': 'field', 'field_name': 'employee_name', 'demo_value': 'Riya'}),
                (0, 0, {'name': '{{2}}', 'line_type': 'body', 'field_type': 'field', 'field_name': 'document_title', 'demo_value': 'Leave Policy 2026'}),
                (0, 0, {'name': '{{3}}', 'line_type': 'body', 'field_type': 'field', 'field_name': 'due_date_text', 'demo_value': '15 Dec 2026'}),
                (0, 0, {'name': '{{4}}', 'line_type': 'body', 'field_type': 'field', 'field_name': 'ack_url', 'demo_value': 'https://example.com/policy/ack/abc'}),
            ],
        }

    @api.model
    def _get_whatsapp_safe_fields(self):
        """Fields the WhatsApp templates of this app may print. WhatsApp refuses any other field to a user who is
        not an administrator, even in sudo: without this, the first circulation by an HR Officer failed."""
        return {'employee_name', 'document_title', 'due_date_text', 'ack_url'}

    def _wa_get_safe_phone_fields(self):
        """The employee's mobile is the WhatsApp number of every template of this app (same rule as above)."""
        parent = super()._wa_get_safe_phone_fields() if hasattr(super(), '_wa_get_safe_phone_fields') else []
        return list(parent) + ['employee_phone']

    def _get_or_create_wa_template(self, kind):
        if not self._whatsapp_installed():
            return False
        xmlid_name = {'initial': 'wa_template_policy_request', 'reminder': 'wa_template_policy_reminder',
                      'otp': 'wa_template_policy_code'}.get(kind, 'wa_template_policy_request')
        template = self.env.ref('hr_policy_circular.%s' % xmlid_name, raise_if_not_found=False)
        vals = self._wa_template_vals(kind if kind in ('reminder', 'otp') else 'initial')
        # the WhatsApp app does not have every option in every release: keep what this one knows
        vals = {key: value for key, value in vals.items() if key in self.env['whatsapp.template']._fields}
        if template:
            if template.status != 'approved':
                template.sudo().write(vals)
            return template
        template = self.env['whatsapp.template'].sudo().create(vals)
        self.env['ir.model.data'].sudo().create({
            'name': xmlid_name, 'module': 'hr_policy_circular', 'model': 'whatsapp.template',
            'res_id': template.id, 'noupdate': True,
        })
        return template

    def _send_whatsapp(self, kind, code=None):
        self.ensure_one()
        phone = (self.employee_phone or '').strip()
        if not phone:
            self._log(kind, 'whatsapp', 'skipped', note=_("No mobile number on the employee."))
            return False
        try:
            with self.env.cr.savepoint():
                template = self._get_or_create_wa_template(kind)
        except Exception as err:
            # a template that cannot be prepared is a failed send, never a failed circulation
            _logger.warning("Policy %s WhatsApp template failed for %s: %s", kind, self.display_name, err)
            self._log(kind, 'whatsapp', 'failed', phone, str(err))
            return False
        if not template:
            return False
        if template.status != 'approved':
            status = dict(template._fields['status']._description_selection(self.env)).get(template.status, template.status)
            self._log(kind, 'whatsapp', 'skipped', phone,
                      _("WhatsApp template \"%(name)s\" is not approved yet (%(status)s).", name=template.name, status=status))
            return False
        try:
            with self.env.cr.savepoint():
                vals = {'res_model': self._name, 'res_ids': repr([self.id]), 'wa_template_id': template.id}
                if kind == 'otp':
                    vals.update({'free_text_1': code, 'free_text_2': str(self.company_id.policy_otp_minutes or 10)})
                composer = self.env['whatsapp.composer'].sudo().with_context(
                    active_model=self._name, active_ids=[self.id], default_phone=phone).create(vals)
                messages = composer._send_whatsapp_template(force_send_by_cron=(kind != 'otp'))
                if kind == 'otp' and messages:
                    # the composer logs the sent text in the request's chatter, which HR and the managers read:
                    # keep the fact, not the code
                    messages.mail_message_id.sudo().write(
                        {'body': Markup('<p>%s</p>') % _("One-time code sent by WhatsApp.")})
        except Exception as err:
            _logger.warning("Policy %s WhatsApp failed for %s: %s", kind, self.display_name, err)
            self._log(kind, 'whatsapp', 'failed', phone, str(err))
            return False
        message = messages[:1] if messages else False
        if not message:
            self._log(kind, 'whatsapp', 'failed', phone, _("No WhatsApp message was created."))
            return False
        if message.state == 'error':
            reason = dict(message._fields['failure_type']._description_selection(self.env)).get(message.failure_type)
            self._log(kind, 'whatsapp', 'failed', phone, reason or message.failure_reason or _("WhatsApp error"),
                      wa_message_ref=message.id)
            return False
        self._log(kind, 'whatsapp', 'sent', phone, wa_message_ref=message.id)
        return True

    # ------------------------------------------------------------------
    # one-time code for the secure link (employees without a login)
    # ------------------------------------------------------------------
    def _otp_channels(self):
        """Channels able to carry a code to this employee: [(key, label, masked destination)]."""
        self.ensure_one()
        channels = []
        phone = (self.employee_phone or '').strip()
        email = email_normalize(self.employee_email or '')
        company = self.company_id
        if phone and company.policy_channel_whatsapp and self._whatsapp_installed():
            template = self.sudo()._get_or_create_wa_template('otp')
            if template and template.status == 'approved':
                channels.append(('whatsapp', _('WhatsApp'), self._mask(phone)))
        if phone and company.policy_channel_sms and self._sms_installed():
            channels.append(('sms', _('SMS'), self._mask(phone)))
        if email and company.policy_channel_email:
            channels.append(('email', _('Email'), self._mask(email)))
        return channels

    @staticmethod
    def _mask(value):
        value = value or ''
        if '@' in value:
            name, _sep, domain = value.partition('@')
            return '%s***@%s' % (name[:2], domain)
        digits = value[-10:]
        return '*' * max(len(value) - 4, 0) + digits[-4:]

    def _otp_send(self, channel):
        self.ensure_one()
        code = self.env['policy.otp'].sudo()._issue(self, channel)
        if channel == 'whatsapp':
            ok = self.sudo()._send_whatsapp('otp', code=code)
        elif channel == 'sms':
            ok = self.sudo()._send_sms('otp', code=code)
        else:
            ok = self.sudo()._send_email('otp', code=code)
        return ok

    # ------------------------------------------------------------------
    # Sign app (Enterprise) - one request per employee
    # ------------------------------------------------------------------
    def _sign_create_request(self):
        if not self._sign_installed():
            return False
        SignRequest = self.env['sign.request'].sudo()
        role = self.env.ref('sign.sign_item_role_default')
        for ack in self.sudo():
            if ack.validation_method != 'esign' or ack.state not in OPEN_ACK_STATES or ack.sign_request_ref:
                continue
            doc = ack.document_id
            try:
                template = doc._sign_prepare_template()
            except Exception as err:
                ack.write({'sign_error': str(err)[:250]})
                continue
            partner = ack._ensure_partner()
            if not partner or not email_normalize(partner.email or ''):
                ack.write({'sign_error': _("E-signature needs an email address on the employee (work email).")})
                continue
            try:
                with self.env.cr.savepoint():
                    request = SignRequest.with_context(no_sign_mail=True).create({
                        'template_id': template.id,
                        'reference': '%s %s - %s' % (doc.name, doc.title, ack.employee_id.name),
                        'subject': _("Please sign: %s", doc.title),
                        'request_item_ids': [Command.create({'partner_id': partner.id, 'role_id': role.id})],
                        'reminder_enabled': False,
                        'communication_company_id': doc.company_id.id,
                        # Sign attaches the signed copy to this record on completion; ir.attachment.create
                        # catches that and marks the request acknowledged at once.
                        'reference_doc': '%s,%d' % (ack._name, ack.id),
                    })
                    # Our own notifications are the only messages; Sign's follower mails stay off.
                    request.message_unsubscribe(partner_ids=partner.ids)
            except Exception as err:
                _logger.warning("Sign request for %s failed: %s", ack.display_name, err)
                ack.write({'sign_error': str(err)[:250]})
                continue
            ack.write({'sign_request_ref': request.id, 'sign_request_item_ref': request.request_item_ids[:1].id,
                       'sign_error': False})
        return True

    def _sign_link(self, create=False):
        self.ensure_one()
        if not self._sign_installed():
            return False
        if not self.sign_request_ref and create:
            self._sign_create_request()
        if not self.sign_request_ref:
            return False
        item = self.env['sign.request.item'].sudo().browse(self.sign_request_item_ref).exists()
        if not item:
            return False
        return '/sign/document/%d/%s' % (self.sign_request_ref, item.access_token)

    def _sign_sync(self):
        """Pull the result of the signature requests: signed -> acknowledged with the signed copy kept."""
        if not self._sign_installed():
            return False
        SignRequest = self.env['sign.request'].sudo()
        for ack in self.sudo().filtered(lambda a: a.validation_method == 'esign' and a.sign_request_ref
                                        and a.state in OPEN_ACK_STATES):
            request = SignRequest.browse(ack.sign_request_ref).exists()
            if not request:
                ack.write({'sign_request_ref': False, 'sign_request_item_ref': False})
                continue
            if request.state == 'signed':
                item = request.request_item_ids[:1]
                log = self.env['sign.log'].sudo().search(
                    [('sign_request_item_id', '=', item.id), ('action', '=', 'sign')], order='log_date desc', limit=1)
                # Sign may already have attached the signed copy to this record (reference_doc); copy only
                # what is missing (the certificate, or everything on older requests), never twice.
                Attachment = self.env['ir.attachment'].sudo().with_context(policy_sign_syncing=True)
                existing = Attachment.search([('res_model', '=', ack._name), ('res_id', '=', ack.id)])
                copies = Attachment
                for att in request.completed_document_attachment_ids:
                    same = existing.filtered(lambda e: e.name == att.name and e.file_size == att.file_size)[:1]
                    # the copy is made with the syncing flag, or the attachment hook would run this sync a second
                    # time from inside and the request would be acknowledged (and logged) twice
                    copies |= same or att.with_context(policy_sign_syncing=True).copy(
                        {'res_model': ack._name, 'res_id': ack.id, 'name': att.name})
                if ack.state not in OPEN_ACK_STATES:
                    continue
                signed = copies.filtered(lambda a: 'certificate' not in (a.name or '').lower())[:1] or copies[:1]
                ack._mark_acknowledged(
                    when=log.log_date or request.completion_date or fields.Datetime.now(),
                    ip=log.ip if log else None, user_agent='Sign app', channel='sign',
                    ack_user=ack.employee_id.user_id or None, signed_attachments=copies, signed_document=signed)
            elif request.state in ('canceled', 'expired'):
                ack.write({'sign_request_ref': False, 'sign_request_item_ref': False,
                           'sign_error': _("The signature request was %s; a new one is created on the next notification.",
                                           request.state)})
        return True

    def _sign_cancel(self):
        if not self._sign_installed():
            return False
        SignRequest = self.env['sign.request'].sudo()
        for ack in self.sudo().filtered('sign_request_ref'):
            request = SignRequest.browse(ack.sign_request_ref).exists()
            if request and request.state in ('sent', 'shared', 'scheduled'):
                try:
                    with self.env.cr.savepoint():
                        request.cancel()
                except Exception as err:
                    _logger.warning("Cancelling sign request %s failed: %s", request.id, err)
        return True

    # ------------------------------------------------------------------
    # scheduled job: sign sync, overdue, reminders, escalations
    # ------------------------------------------------------------------
    @api.model
    def _company_local_now(self, company):
        tz = pytz.timezone(company.partner_id.tz or self.env.user.tz or 'UTC')
        return fields.Datetime.now().replace(tzinfo=pytz.utc).astimezone(tz)

    @api.model
    def _cron_run(self):
        self.sudo()._cron_sign_sync()
        for company in self.env['res.company'].sudo().search([]):
            local_now = self._company_local_now(company)
            today = local_now.date()
            self.sudo()._cron_mark_overdue(company, today)
            send_hour = company.policy_send_hour or 0.0
            if local_now.hour + local_now.minute / 60.0 < send_hour:
                continue
            self.sudo()._cron_reminders(company, today)
            self.sudo()._cron_escalations(company, today)
        return True

    @api.model
    def _cron_sign_sync(self):
        if not self._sign_installed():
            return
        acks = self.search([('validation_method', '=', 'esign'), ('state', 'in', OPEN_ACK_STATES),
                            ('sign_request_ref', '!=', 0), ('document_state', '=', 'circulation')])
        acks._sign_sync()

    @api.model
    def _cron_mark_overdue(self, company, today):
        acks = self.search([('company_id', '=', company.id), ('document_state', '=', 'circulation'),
                            ('state', 'in', ('pending', 'notified', 'viewed')), ('due_date', '<', today)])
        acks.write({'state': 'overdue'})

    @api.model
    def _cron_reminders(self, company, today):
        # an employee who has left (archived) is not chased: the request stays open for HR to exempt
        acks = self.search([('company_id', '=', company.id), ('document_state', '=', 'circulation'),
                            ('state', 'in', OPEN_ACK_STATES), ('employee_id.active', '=', True)])
        due = self.browse()
        for ack in acks:
            doc = ack.document_id
            if ack.reminder_count >= (doc.reminder_max or 0):
                continue
            if ack.last_reminder_on and self._local_date(ack.last_reminder_on, company) == today:
                continue
            if ack.reminder_count == 0:
                start = self._local_date(ack.create_date, company)
                if (today - start).days < (doc.reminder_first_days or 0):
                    continue
            else:
                last = self._local_date(ack.last_reminder_on, company)
                if (today - last).days < max(doc.reminder_every_days or 1, 1):
                    continue
            due |= ack
        if due:
            due._notify('reminder')
        return due

    @api.model
    def _local_date(self, dt, company):
        if not dt:
            return False
        tz = pytz.timezone(company.partner_id.tz or self.env.user.tz or 'UTC')
        return dt.replace(tzinfo=pytz.utc).astimezone(tz).date()

    @api.model
    def _cron_escalations(self, company, today):
        acks = self.search([('company_id', '=', company.id), ('document_state', '=', 'circulation'),
                            ('state', 'in', OPEN_ACK_STATES), ('due_date', '!=', False),
                            ('employee_id.active', '=', True)])
        by_manager = defaultdict(lambda: self.browse())
        for ack in acks:
            doc = ack.document_id
            if (today - ack.due_date).days < (doc.escalation_days if doc.escalation_days is not None else 1):
                continue
            if ack.escalated_on:
                last = self._local_date(ack.escalated_on, company)
                if (today - last).days < max(doc.escalation_repeat_days or 7, 1):
                    continue
            manager = ack.employee_id.parent_id
            by_manager[manager] |= ack
        for manager, group in by_manager.items():
            self._send_escalation(company, manager, group)
        return True

    @api.model
    def _send_escalation(self, company, manager, acks):
        """One digest per Reporting Manager (email + inbox); HR copies always receive it."""
        now = fields.Datetime.now()
        base_url = self.env['ir.config_parameter'].sudo().get_param('web.base.url', '')
        hr_emails = [u.email_formatted for u in company.policy_hr_user_ids if u.email]
        manager_email = manager.work_email or manager.user_id.email if manager else False
        recipients = ([manager_email] if manager_email else []) + hr_emails
        body = self.env['ir.qweb']._render('hr_policy_circular.mail_escalation_digest', {
            'manager': manager, 'acks': acks, 'company': company, 'base_url': base_url,
            'by_document': acks.grouped('document_id'),
        })
        subject = _("%(count)s pending policy acknowledgement(s) in your team", count=len(acks)) if manager else \
            _("%(count)s overdue policy acknowledgement(s) without a reporting manager", count=len(acks))
        if recipients and company.policy_channel_email:
            self.env['mail.mail'].sudo().create({
                'subject': subject,
                'body_html': body,
                'email_to': ', '.join(recipients),
                'email_from': company.email_formatted or self.env.user.email_formatted,
                'auto_delete': False,
                'model': 'policy.document',
                'res_id': acks[:1].document_id.id,
            })
        manager_user = manager.user_id if manager else self.env['res.users']
        if manager_user and manager_user.notification_type == 'inbox':
            acks[:1].sudo().message_notify(
                partner_ids=manager_user.partner_id.ids, subject=subject,
                body=_("%(count)s employee(s) in your team have not acknowledged: %(names)s",
                       count=len(acks), names=', '.join(acks.employee_id.mapped('name')[:15])),
                model='policy.acknowledgement', res_id=acks[:1].id)
        for ack in acks:
            ack._log('escalation', 'email', 'sent' if recipients else 'skipped',
                     ', '.join(recipients) or False,
                     None if recipients else _("Reporting manager has no email and no HR copy is set."))
        acks.write({'escalated_on': now})
        for ack in acks:
            ack.escalation_count += 1
        return True

# -*- coding: utf-8 -*-
import hashlib
import secrets
from datetime import timedelta

import pytz

from odoo import SUPERUSER_ID, _, api, fields, models
from odoo.exceptions import AccessError, UserError, ValidationError
from odoo.fields import Domain

OPEN_ACK_STATES = ('pending', 'notified', 'viewed', 'overdue')
DONE_ACK_STATES = ('acknowledged', 'exempted')

# Fields HR may still change after the circulation is closed (everything else is read-only then).
WRITABLE_WHEN_CLOSED = {
    'state', 'active', 'close_reason', 'closed_on', 'closed_by_id', 'review_date', 'tag_ids',
    'message_follower_ids', 'message_ids', 'activity_ids', 'color', 'superseded_by_ids',
}
# Fields locked once the document has been circulated (the audience and the plan stay editable).
LOCKED_AFTER_CIRCULATION = {'pdf_file', 'pdf_filename', 'validation_method', 'type_id', 'declaration_text',
                            'approval_state', 'approver_email', 'approved_on'}
# Written by the app's own steps only (Send Code, Circulate, Close and so on), never by hand.
ACTION_ONLY = {'state', 'approval_state', 'approved_on', 'approval_code_sent_on', 'circulated_on', 'circulated_by_id',
               'closed_on', 'closed_by_id', 'close_reason', 'sign_template_ref', 'pdf_checksum'}
# What the screen sends for a new document: accepted, anything else in those fields is refused.
NEW_DOCUMENT_VALUES = {'state': 'draft', 'approval_state': 'none'}
# The app's own steps mark their writes with this value. It is made anew in every server process and never
# leaves it, so a context key sent with a request from outside lifts no lock.
_FORCE = secrets.token_hex(16)


class PolicyDocument(models.Model):
    _name = 'policy.document'
    _description = 'Policy / Circular'
    _inherit = ['mail.thread', 'mail.activity.mixin']
    _order = 'circulated_on desc, id desc'

    # ---- identity ----
    name = fields.Char(string='Number', readonly=True, copy=False, default=lambda self: _('New'), tracking=True)
    title = fields.Char(required=True, tracking=True)
    type_id = fields.Many2one('policy.document.type', string='Type', required=True, tracking=True,
                              default=lambda self: self.env['policy.document.type'].search([], limit=1))
    tag_ids = fields.Many2many('policy.document.tag', string='Categories')
    version = fields.Char(default='1.0', tracking=True)
    supersedes_id = fields.Many2one('policy.document', string='Replaces', copy=False, tracking=True,
                                    domain="[('id', '!=', id), ('company_id', '=', company_id)]",
                                    help="The earlier version of this document that this one replaces. Pick it when you issue a "
                                         "revised policy or circular: the two stay linked, and when this one is circulated a "
                                         "note is added on the old one. The old circulation is not closed by itself; close it "
                                         "once the new one is out.")
    superseded_by_ids = fields.One2many('policy.document', 'supersedes_id', string='Replaced By')
    effective_date = fields.Date(tracking=True)
    review_date = fields.Date(help="A reminder for HR to review the document. Employees are not notified.")
    summary = fields.Html(help="Shown above the document on the employee page and in the notification.")
    company_id = fields.Many2one('res.company', required=True, default=lambda self: self.env.company, tracking=True)
    active = fields.Boolean(default=True)
    color = fields.Integer()

    # ---- file ----
    pdf_file = fields.Binary(string='PDF', attachment=True, copy=False)
    pdf_filename = fields.Char(copy=False)
    pdf_checksum = fields.Char(string='File Fingerprint', compute='_compute_pdf_checksum', store=True)
    annex_ids = fields.Many2many('ir.attachment', 'policy_document_annex_rel', 'document_id', 'attachment_id',
                                 string='Annexures', copy=False)

    # ---- approval: the approver receives a one-time code by email; entering it records the approval ----
    require_approval = fields.Boolean(related='company_id.policy_require_approval')
    approval_state = fields.Selection([
        ('none', 'Not Approved'),
        ('code_sent', 'Code Sent'),
        ('approved', 'Approved'),
    ], string='Approval', default='none', required=True, copy=False, tracking=True)
    approver_email = fields.Char(string='Approver Email', copy=False, tracking=True,
                                 help="The one-time code goes to this address. Entering the code records the approval "
                                      "under this name, with the date and the time.")
    approval_code_sent_on = fields.Datetime(string='Code Sent On', copy=False)
    show_sent_code_email = fields.Boolean(compute='_compute_show_sent_code_email',
                                          help="Test copies only (training, demo): the code email is kept for an administrator.")
    approved_on = fields.Datetime(string='Approved On', copy=False)
    approved_by = fields.Char(string='Approved By', tracking=True, copy=False)
    approval_date = fields.Date(tracking=True, copy=False)
    approval_reference = fields.Char(help="Minutes number, email reference or note.")
    approval_file = fields.Binary(string='Approval Document', attachment=True, copy=False)
    approval_filename = fields.Char(copy=False)

    # ---- acknowledgement rules ----
    declaration_text = fields.Text(required=True, default=lambda self: self.env.company.policy_declaration_text)
    validation_method = fields.Selection([
        ('tick', 'Declaration Tick'),
        ('esign', 'E-Signature'),
    ], required=True, default=lambda self: self._default_validation_method(), tracking=True,
        help="Declaration Tick: the employee ticks the declaration and submits. "
             "E-Signature: the employee signs the PDF through the Sign app (Enterprise edition).")
    sign_available = fields.Boolean(compute='_compute_sign_available')
    sign_template_ref = fields.Integer(string='Sign Template Id', copy=False, readonly=True)
    due_days = fields.Integer(string='Acknowledge Within (days)', default=lambda self: self.env.company.policy_due_days)
    due_date = fields.Date(tracking=True, copy=False)
    reminder_first_days = fields.Integer(string='First Reminder After (days)',
                                         default=lambda self: self.env.company.policy_reminder_first_days)
    reminder_every_days = fields.Integer(string='Then Every (days)',
                                         default=lambda self: self.env.company.policy_reminder_every_days)
    reminder_max = fields.Integer(string='Maximum Reminders', default=lambda self: self.env.company.policy_reminder_max)
    escalation_days = fields.Integer(string='Escalate (days after due date)',
                                     default=lambda self: self.env.company.policy_escalation_days)
    escalation_repeat_days = fields.Integer(string='Repeat Escalation Every (days)',
                                            default=lambda self: self.env.company.policy_escalation_repeat_days)

    # ---- state ----
    state = fields.Selection([
        ('draft', 'Draft'),
        ('circulation', 'In Circulation'),
        ('closed', 'Closed'),
        ('cancelled', 'Cancelled'),
    ], default='draft', required=True, tracking=True, copy=False, index=True)
    circulated_on = fields.Datetime(readonly=True, copy=False)
    circulated_by_id = fields.Many2one('res.users', readonly=True, copy=False)
    closed_on = fields.Datetime(readonly=True, copy=False)
    closed_by_id = fields.Many2one('res.users', readonly=True, copy=False)
    close_reason = fields.Text(readonly=True, copy=False)

    # ---- audience (step 3) ----
    all_employees = fields.Boolean(string='Everyone', help="Every active employee of the audience companies.")
    employee_ids = fields.Many2many('hr.employee', 'policy_document_employee_rel', 'document_id', 'employee_id',
                                    string='Employees')
    department_ids = fields.Many2many('hr.department', 'policy_document_department_rel', 'document_id', 'department_id',
                                      string='Departments')
    include_sub_departments = fields.Boolean(string='Include Sub-departments', default=True)
    location_ids = fields.Many2many('hr.work.location', 'policy_document_location_rel', 'document_id', 'location_id',
                                    string='Work Locations')
    job_ids = fields.Many2many('hr.job', 'policy_document_job_rel', 'document_id', 'job_id', string='Designations')
    category_ids = fields.Many2many('hr.employee.category', 'policy_document_category_rel', 'document_id', 'category_id',
                                    string='Employee Tags')
    audience_company_ids = fields.Many2many('res.company', 'policy_document_company_rel', 'document_id', 'company_id',
                                            string='Audience Companies', default=lambda self: self.env.company)
    exclude_employee_ids = fields.Many2many('hr.employee', 'policy_document_exclude_rel', 'document_id', 'employee_id',
                                            string='Exclude')
    audience_count = fields.Integer(compute='_compute_audience_count', string='Will Reach')
    unassigned_count = fields.Integer(compute='_compute_unassigned_count', string='Employees Without Department')

    # ---- acknowledgements ----
    ack_ids = fields.One2many('policy.acknowledgement', 'document_id', string='Acknowledgements')
    log_ids = fields.One2many('policy.notification.log', 'document_id', string='Delivery Log')
    ack_total = fields.Integer(string='Requests', compute='_compute_ack_counts', store=True)
    ack_done = fields.Integer(string='Acknowledged', compute='_compute_ack_counts', store=True)
    ack_pending = fields.Integer(string='Pending', compute='_compute_ack_counts', store=True)
    ack_overdue = fields.Integer(string='Overdue', compute='_compute_ack_counts', store=True)
    ack_exempt = fields.Integer(string='Exempted', compute='_compute_ack_counts', store=True)
    ack_not_done = fields.Integer(string='Not Acknowledged at Closure', compute='_compute_ack_counts', store=True)
    completion_pct = fields.Float(string='Completion', compute='_compute_ack_counts', store=True, aggregator='avg')
    sign_error_count = fields.Integer(compute='_compute_ack_counts', store=True)

    _due_days_positive = models.Constraint('CHECK (due_days > 0)', 'Acknowledge Within must be at least one day.')

    # ------------------------------------------------------------------
    # defaults / computes
    # ------------------------------------------------------------------
    @api.model
    def _default_validation_method(self):
        method = self.env.company.policy_default_method or 'tick'
        if method == 'esign' and not self.env['policy.acknowledgement']._sign_installed():
            method = 'tick'
        return method

    def _compute_sign_available(self):
        available = self.env['policy.acknowledgement']._sign_installed()
        for doc in self:
            doc.sign_available = available

    @api.depends('pdf_file')
    def _compute_pdf_checksum(self):
        for doc in self:
            raw = doc._pdf_bytes()
            doc.pdf_checksum = hashlib.sha256(raw).hexdigest() if raw else False

    @api.depends('all_employees', 'employee_ids', 'department_ids', 'include_sub_departments', 'location_ids',
                 'job_ids', 'category_ids', 'audience_company_ids', 'exclude_employee_ids')
    def _compute_audience_count(self):
        for doc in self:
            doc.audience_count = len(doc._audience_employees())

    @api.depends('ack_ids.state', 'ack_ids.sign_error')
    def _compute_ack_counts(self):
        for doc in self:
            acks = doc.ack_ids
            total = len(acks)
            done = len(acks.filtered(lambda a: a.state == 'acknowledged'))
            exempt = len(acks.filtered(lambda a: a.state == 'exempted'))
            doc.ack_total = total
            doc.ack_done = done
            doc.ack_exempt = exempt
            doc.ack_overdue = len(acks.filtered(lambda a: a.state == 'overdue'))
            doc.ack_pending = len(acks.filtered(lambda a: a.state in OPEN_ACK_STATES))
            doc.ack_not_done = len(acks.filtered(lambda a: a.state == 'not_acknowledged'))
            base = total - exempt
            doc.completion_pct = round(100.0 * done / base, 1) if base > 0 else 0.0
            doc.sign_error_count = len(acks.filtered(lambda a: a.sign_error and a.state in OPEN_ACK_STATES))

    @api.depends('name', 'title')
    def _compute_display_name(self):
        for doc in self:
            doc.display_name = '%s %s' % (doc.name, doc.title) if doc.name and doc.name != _('New') else (doc.title or '')

    # ------------------------------------------------------------------
    # CRUD
    # ------------------------------------------------------------------
    @api.model_create_multi
    def create(self, vals_list):
        for vals in vals_list:
            self._refuse_hand_written(vals, new=True)
            if not vals.get('name') or vals['name'] == _('New'):
                type_id = vals.get('type_id') or self.default_get(['type_id']).get('type_id')
                doc_type = self.env['policy.document.type'].browse(type_id)
                vals['name'] = doc_type._next_number() if doc_type else _('New')
        return super().create(vals_list)

    def _refuse_hand_written(self, vals, new=False):
        """The status, the approval and the circulation details are recorded by the buttons, never typed in."""
        if self.env.su:
            return
        if new:
            typed = {key for key in ACTION_ONLY & set(vals) if vals[key] and vals[key] != NEW_DOCUMENT_VALUES.get(key)}
        else:
            typed = ACTION_ONLY & set(vals)
        if typed:
            raise AccessError(_("The status, the approval and the circulation details are recorded by the buttons "
                                "(Send Code, Circulate, Close and so on). They cannot be written by hand."))
        if vals.get('approved_by') or vals.get('approval_date') or (not new and {'approved_by', 'approval_date'} & set(vals)):
            if new:
                companies = self.env['res.company'].browse(vals.get('company_id') or self.env.company.id)
            else:
                companies = self.mapped('company_id')
            if any(company.policy_require_approval for company in companies.sudo()):
                raise AccessError(_("The approval is recorded by the approver's code, not by hand."))

    def write(self, vals):
        if self.env.context.get('policy_force_write') != _FORCE:
            touched = set(vals)
            if touched & LOCKED_AFTER_CIRCULATION and any(d.state != 'draft' for d in self):
                raise UserError(_("The PDF, the type, the declaration text and the validation method are locked "
                                  "once a document has been circulated. Create a new version instead."))
            if (touched - WRITABLE_WHEN_CLOSED) and any(d.state == 'closed' for d in self):
                raise UserError(_("A closed document is read-only. An HR Manager can reopen it."))
            if touched & {'approval_state', 'approved_on'}:
                raise UserError(_("The approval is recorded by the approver's code, not by hand."))
            if 'approver_email' in vals and any(d.approval_state == 'approved' for d in self):
                raise UserError(_("The document is approved under this address. An HR Manager can reset the approval."))
            self._refuse_hand_written(vals)
        res = super().write(vals)
        if 'due_date' in vals and vals['due_date']:
            self.ack_ids.filtered(lambda a: a.state in OPEN_ACK_STATES).sudo().write({'due_date': vals['due_date']})
        return res

    def unlink(self):
        if any(d.state not in ('draft', 'cancelled') for d in self):
            raise UserError(_("Only draft or cancelled documents can be deleted. Archive closed documents instead."))
        return super().unlink()

    @api.constrains('validation_method')
    def _check_validation_method(self):
        for doc in self:
            if doc.validation_method == 'esign' and not doc.sign_available:
                raise ValidationError(_("E-signature needs the Sign app (Enterprise edition). Use Declaration Tick."))

    @api.constrains('pdf_file')
    def _check_pdf_file(self):
        for doc in self:
            data = doc._pdf_bytes()
            if data and b'%PDF' not in data[:1024]:
                raise ValidationError(_("This file is not a PDF. Save or scan the document as a PDF, then upload it again."))

    @api.onchange('type_id')
    def _onchange_type_id(self):
        # Keep the number consistent with the type while still in draft (before the first save there is none yet).
        pass

    @api.onchange('due_days')
    def _onchange_due_days(self):
        if self.state == 'draft' and self.due_days:
            self.due_date = fields.Date.context_today(self) + timedelta(days=self.due_days)

    # ------------------------------------------------------------------
    # helpers
    # ------------------------------------------------------------------
    def _pdf_bytes(self):
        self.ensure_one()
        value = self.pdf_file
        if not value:
            return b''
        content = getattr(value, 'content', None)
        if content is not None:
            return content
        if isinstance(value, bytes):
            import base64
            try:
                return base64.b64decode(value)
            except Exception:
                return value
        return b''

    def _audience_domain(self):
        """Domain on hr.employee for the audience of this document, or None when nobody is selected."""
        self.ensure_one()
        companies = self.audience_company_ids or self.company_id
        base = Domain([('active', '=', True), ('company_id', 'in', companies.ids)])
        if self.all_employees:
            domain = base
        else:
            parts = []
            if self.employee_ids:
                parts.append(Domain('id', 'in', self.employee_ids.ids))
            if self.department_ids:
                operator = 'child_of' if self.include_sub_departments else 'in'
                parts.append(Domain('department_id', operator, self.department_ids.ids))
            if self.location_ids:
                parts.append(Domain('work_location_id', 'in', self.location_ids.ids))
            if self.job_ids:
                parts.append(Domain('job_id', 'in', self.job_ids.ids))
            if self.category_ids:
                parts.append(Domain('category_ids', 'in', self.category_ids.ids))
            if not parts:
                return None
            domain = base & Domain.OR(parts)
        if self.exclude_employee_ids:
            domain &= Domain('id', 'not in', self.exclude_employee_ids.ids)
        return domain

    def _audience_employees(self):
        self.ensure_one()
        domain = self._audience_domain()
        if domain is None:
            return self.env['hr.employee']
        return self.env['hr.employee'].sudo().search(domain)

    def _audience_companies(self):
        self.ensure_one()
        return self.audience_company_ids or self.company_id

    @api.depends('audience_company_ids', 'company_id')
    def _compute_unassigned_count(self):
        Employee = self.env['hr.employee'].sudo()
        for doc in self:
            doc.unassigned_count = Employee.search_count([('department_id', '=', False),
                                                          ('company_id', 'in', doc._audience_companies().ids)])

    def action_view_unassigned(self):
        """The employees of the audience companies who have no department (read-only dialog)."""
        self.ensure_one()
        return self.env['hr.employee']._policy_readonly_action(
            [('department_id', '=', False), ('company_id', 'in', self._audience_companies().ids)],
            _("Employees without a department: %(count)s", count=self.unassigned_count))

    def action_view_audience(self):
        """Who will receive the document with the current audience, department-wise (read-only)."""
        self.ensure_one()
        return self.env['hr.employee']._policy_readonly_action(
            [('id', 'in', self._audience_employees().ids)], _("%(title)s: who will receive it", title=self.title),
            search_default_group_department=1)

    def _missing_employees(self):
        """Audience members who have no request yet (used by Circulate and by Refresh Audience)."""
        self.ensure_one()
        return self._audience_employees() - self.ack_ids.employee_id

    # ------------------------------------------------------------------
    # approval by one-time code
    # ------------------------------------------------------------------
    def _check_approved(self):
        for doc in self:
            if doc.require_approval and doc.approval_state != 'approved':
                raise UserError(_("The document is not approved yet. Approval tab: enter the approver's email, press "
                                  "Send Code, then Enter Code with the code the approver received. Circulation opens "
                                  "after that."))

    def _approver_display(self):
        """'Name (email)' when the address belongs to a user or an employee, else the address."""
        self.ensure_one()
        email = (self.approver_email or '').strip()
        user = self.env['res.users'].sudo().search(['|', ('login', '=ilike', email), ('email', '=ilike', email)], limit=1)
        name = user.name
        if not name:
            name = self.env['hr.employee'].sudo().search([('work_email', '=ilike', email)], limit=1).name
        return '%s (%s)' % (name, email) if name else email

    def action_send_approval_code(self):
        self.ensure_one()
        if self.state != 'draft':
            raise UserError(_("Approval is asked while the document is in draft."))
        if self.approval_state == 'approved':
            raise UserError(_("This document is already approved."))
        email = (self.approver_email or '').strip()
        if not email or '@' not in email or ' ' in email:
            raise UserError(_("Enter the approver's email address first."))
        code = self.env['policy.otp'].sudo()._issue(self, 'email')
        template = self.env.ref('hr_policy_circular.mail_template_policy_approval_code')
        # The mail is NOT linked to the document: a linked mail shows in the chatter, and every HR user who can
        # open the document could read the code and approve without the approver.
        # It is also created by the system with the company as author: the author and the creator of a message can
        # read it, and the code must stay with the approver, not with the HR user who asks for it.
        # On a live server the email is deleted once sent: the code then exists only in the approver's mailbox.
        # A test copy (training, demo) keeps it, so that an administrator can read it ("Open the sent email").
        requester = self.env.user
        email_from = self.company_id.email_formatted or requester.email_formatted
        template.with_user(SUPERUSER_ID).with_context(policy_code=code, policy_requester=requester.name).send_mail(
            self.id, force_send=True,
            email_values={'email_to': email, 'recipient_ids': [], 'model': False, 'res_id': False,
                          'author_id': self.company_id.partner_id.id, 'email_from': email_from,
                          'auto_delete': not self._keep_code_emails()})
        minutes = self.company_id.policy_otp_minutes or 10
        self.with_context(policy_force_write=_FORCE).write({
            'approval_state': 'code_sent', 'approval_code_sent_on': fields.Datetime.now(), 'approver_email': email})
        self.message_post(body=_("Approval code sent to %(email)s (asked by %(user)s). It is valid for %(minutes)s minutes.",
                                 email=email, user=self.env.user.name, minutes=minutes))
        return {
            'type': 'ir.actions.client', 'tag': 'display_notification',
            'params': {'type': 'success', 'title': _("Code sent"),
                       'message': _("A 6-digit code was emailed to %s. Ask the approver for it, then press Enter Code.", email),
                       'next': {'type': 'ir.actions.act_window_close'}},
        }

    def action_open_approval_mail(self):
        """Admins only, for servers that do not deliver mail (training, demo): the email that carries the code."""
        self.ensure_one()
        if not self.env.user.has_group('base.group_system'):
            raise AccessError(_("Only an administrator can open the sent email."))
        if not self._keep_code_emails():
            raise UserError(_("The code email is not kept on this server: the approver reads the code in their own mailbox."))
        mail = self._approval_mail()
        if not mail:
            raise UserError(_("No approval email was sent yet."))
        return {
            'type': 'ir.actions.act_window',
            'name': _("Approval email"),
            'res_model': 'mail.mail',
            'res_id': mail.id,
            'view_mode': 'form',
            'target': 'new',
        }

    @api.model
    def _keep_code_emails(self):
        """True on a test copy only (training, demo): system parameter hr_policy_circular.keep_code_emails, or a
        database neutralized the standard way. A live server never keeps an email that carries a code."""
        params = self.env['ir.config_parameter'].sudo()
        return params.get_bool('hr_policy_circular.keep_code_emails') or params.get_bool('database.is_neutralized')

    @api.depends_context('uid')
    def _compute_show_sent_code_email(self):
        show = self._keep_code_emails() and self.env.user.has_group('base.group_system')
        for doc in self:
            doc.show_sent_code_email = show

    def _approval_mail(self):
        """The latest approval-code email of this document (sent unlinked, see action_send_approval_code)."""
        self.ensure_one()
        if not self.approver_email:
            return self.env['mail.mail']
        return self.env['mail.mail'].sudo().search([
            ('model', '=', False), ('email_to', '=', self.approver_email.strip()),
            ('subject', '=like', 'Approval code for %s%%' % self.name)], order='id desc', limit=1)

    def action_open_approval_code_wizard(self):
        self.ensure_one()
        if self.approval_state != 'code_sent':
            raise UserError(_("Send the code to the approver first."))
        return {
            'type': 'ir.actions.act_window',
            'name': _("Enter the approval code"),
            'res_model': 'policy.approval.wizard',
            'view_mode': 'form',
            'target': 'new',
            'context': {'default_document_id': self.id},
        }

    def _approval_verify(self, code):
        self.ensure_one()
        if self.state != 'draft' or self.approval_state == 'approved':
            raise UserError(_("This document is already approved."))
        ok, reason = self.env['policy.otp'].sudo()._verify(self, code)
        if not ok:
            messages = {
                'wrong': _("That code is not right. Check it with the approver and try again."),
                'expired': _("The code has expired. Press Resend Code and ask the approver for the new one."),
                'locked': _("Too many wrong tries. Press Resend Code and ask the approver for the new one."),
                'no_code': _("No code is active. Press Send Code (or Resend Code) first."),
            }
            raise UserError(messages.get(reason, messages['wrong']))
        now = fields.Datetime.now()
        who = self._approver_display()
        self.with_context(policy_force_write=_FORCE).write({
            'approval_state': 'approved', 'approved_on': now, 'approved_by': who,
            'approval_date': fields.Date.context_today(self),
        })
        when = fields.Datetime.context_timestamp(self, now).strftime('%d %b %Y, %H:%M')
        self.message_post(body=_("Approved by %(who)s on %(when)s (%(tz)s): the code emailed to %(email)s was entered by %(user)s.",
                                 who=who, when=when, tz=self.env.user.tz or 'UTC', email=self.approver_email,
                                 user=self.env.user.name))
        return True

    def action_reset_approval(self):
        if not self.env.user.has_group('hr_policy_circular.group_policy_manager'):
            raise AccessError(_("Only an HR Manager can reset an approval."))
        for doc in self:
            if doc.state != 'draft':
                raise UserError(_("Only the approval of a draft document can be reset."))
            self.env['policy.otp'].sudo().search([('document_id', '=', doc.id), ('used', '=', False)]).write({'used': True})
            doc.with_context(policy_force_write=_FORCE).write({
                'approval_state': 'none', 'approval_code_sent_on': False, 'approved_on': False,
                'approved_by': False, 'approval_date': False})
            doc.message_post(body=_("Approval reset by %s.", self.env.user.name))
        return True

    # ------------------------------------------------------------------
    # actions
    # ------------------------------------------------------------------
    def action_open_circulate_wizard(self):
        self.ensure_one()
        if self.state != 'draft':
            raise UserError(_("Only a draft document can be circulated."))
        if not self.pdf_file:
            raise UserError(_("Upload the PDF before circulating the document."))
        if not self._audience_employees():
            raise UserError(_("The audience is empty. Select employees, departments, locations, designations or Everyone."))
        self._check_approved()
        return {
            'type': 'ir.actions.act_window',
            'name': _('Circulate %s', self.display_name),
            'res_model': 'policy.circulate.wizard',
            'view_mode': 'form',
            'target': 'new',
            'context': {'default_document_id': self.id},
        }

    def _action_circulate(self, validation_method=None, due_date=None):
        Ack = self.env['policy.acknowledgement']
        for doc in self:
            if doc.state != 'draft':
                raise UserError(_("Only a draft document can be circulated."))
            if not doc.pdf_file:
                raise UserError(_("Upload the PDF before circulating the document."))
            employees = doc._audience_employees()
            if not employees:
                raise UserError(_("The audience is empty."))
            doc._check_approved()
            method = validation_method or doc.validation_method
            if method == 'esign' and not Ack._sign_installed():
                method = 'tick'
            today = fields.Date.context_today(doc)
            vals = {
                'state': 'circulation',
                'circulated_on': fields.Datetime.now(),
                'circulated_by_id': self.env.user.id,
                'due_date': due_date or doc.due_date or (today + timedelta(days=doc.due_days or 7)),
            }
            if method != doc.validation_method:
                vals['validation_method'] = method
            doc.with_context(policy_force_write=_FORCE).write(vals)
            acks = doc._create_acknowledgements(employees)
            if doc.validation_method == 'esign':
                doc._sign_prepare_template()
                acks._sign_create_request()
            acks._notify('initial')
            doc.message_post(body=_("Circulated to %(count)s employee(s), due on %(due)s, validation by %(method)s.",
                                    count=len(acks), due=fields.Date.to_string(doc.due_date),
                                    method=dict(doc._fields['validation_method']._description_selection(self.env))[doc.validation_method]))
            if doc.supersedes_id and doc.supersedes_id.state == 'circulation':
                doc.supersedes_id.message_post(body=_("Replaced by %s.", doc.display_name))
        return True

    def _create_acknowledgements(self, employees):
        self.ensure_one()
        existing = set(self.ack_ids.employee_id.ids)
        vals_list = []
        for emp in employees:
            if emp.id in existing:
                continue
            vals_list.append({
                'document_id': self.id,
                'employee_id': emp.id,
                'due_date': self.due_date,
                'department_id': emp.department_id.id,
                'job_id': emp.job_id.id,
                'work_location_id': emp.work_location_id.id,
                'manager_id': emp.parent_id.id,
            })
        return self.env['policy.acknowledgement'].sudo().create(vals_list)

    def action_refresh_audience(self):
        """Add the audience members who have no request yet (late joiners, widened audience)."""
        self.ensure_one()
        if self.state != 'circulation':
            raise UserError(_("Only a document in circulation can take more employees."))
        employees = self._missing_employees()
        if not employees:
            return self._notify_user(_("Nobody to add"), _("Every employee of the audience already has a request."))
        acks = self._create_acknowledgements(employees)
        if self.validation_method == 'esign':
            acks._sign_create_request()
        acks._notify('initial')
        self.message_post(body=_("Added %(count)s employee(s): %(names)s", count=len(acks),
                                 names=', '.join(acks.employee_id.mapped('name')[:20])))
        return self._notify_user(_("Requests created"), _("%s employee(s) added and notified.", len(acks)))

    def action_remind_all(self):
        self.ensure_one()
        acks = self.ack_ids.filtered(lambda a: a.state in OPEN_ACK_STATES)
        if not acks:
            return self._notify_user(_("Nothing pending"), _("Everyone has acknowledged or is exempted."))
        acks._notify('reminder', manual=True)
        return self._notify_user(_("Reminders sent"), _("%s employee(s) reminded.", len(acks)))

    def action_retry_sign_requests(self):
        self.ensure_one()
        acks = self.ack_ids.filtered(lambda a: a.state in OPEN_ACK_STATES and not a.sign_request_ref)
        acks._sign_create_request()
        created = acks.filtered('sign_request_ref')
        if created:
            created._notify('initial')
        return self._notify_user(_("Signature requests"), _("%(ok)s created, %(ko)s still missing an email address.",
                                                             ok=len(created), ko=len(acks - created)))

    def action_sync_sign(self):
        before = len(self.ack_ids.filtered(lambda a: a.state == 'acknowledged'))
        self.ack_ids._sign_sync()
        after = len(self.ack_ids.filtered(lambda a: a.state == 'acknowledged'))
        return self._notify_user(_("Signatures refreshed"), _("%s new signature(s) found.", after - before))

    def action_close(self):
        for doc in self:
            if doc.state != 'circulation':
                raise UserError(_("Only a document in circulation can be closed."))
            doc.ack_ids._sign_sync()
            open_acks = doc.ack_ids.filtered(lambda a: a.state in OPEN_ACK_STATES)
            if open_acks:
                raise UserError(_("%s employee(s) have not acknowledged yet. Wait, exempt them with a reason, "
                                  "or use Force Close (HR Manager).", len(open_acks)))
            doc._do_close(reason=False)
        return True

    def _do_close(self, reason):
        self.ensure_one()
        open_acks = self.ack_ids.filtered(lambda a: a.state in OPEN_ACK_STATES)
        if open_acks:
            open_acks._sign_cancel()
            open_acks.sudo().write({'state': 'not_acknowledged', 'closure_note': reason})
            open_acks.sudo().activity_unlink(['mail.mail_activity_data_todo'])
        self.with_context(policy_force_write=_FORCE).write({
            'state': 'closed',
            'closed_on': fields.Datetime.now(),
            'closed_by_id': self.env.user.id,
            'close_reason': reason or False,
        })
        body = _("Closed: %(done)s acknowledged, %(exempt)s exempted, %(open)s not acknowledged.",
                 done=self.ack_done, exempt=self.ack_exempt, open=len(open_acks))
        if reason:
            body += ' ' + _("Reason: %s", reason)
        self.message_post(body=body)
        self._send_closure_summary(open_acks)

    def _send_closure_summary(self, open_acks):
        users = self.company_id.policy_hr_user_ids | self.circulated_by_id
        emails = [u.email_formatted for u in users if u.email]
        if not emails:
            return
        body = self.env['ir.qweb']._render('hr_policy_circular.mail_closure_summary', {
            'doc': self, 'open_acks': open_acks, 'base_url': self.get_base_url(),
        })
        self.env['mail.mail'].sudo().create({
            'subject': _("Closed: %s", self.display_name),
            'body_html': body,
            'email_to': ', '.join(emails),
            'email_from': self.company_id.email_formatted or self.env.user.email_formatted,
            'auto_delete': False,
            'model': self._name,
            'res_id': self.id,
        })

    def _do_reopen(self, reason):
        self.ensure_one()
        if self.state != 'closed':
            raise UserError(_("Only a closed document can be reopened."))
        today = fields.Date.context_today(self)
        acks = self.ack_ids.filtered(lambda a: a.state == 'not_acknowledged')
        for ack in acks:
            ack.sudo().write({
                'state': 'overdue' if ack.due_date and ack.due_date < today else 'pending',
                'closure_note': False,
            })
        self.with_context(policy_force_write=_FORCE).write({
            'state': 'circulation', 'closed_on': False, 'closed_by_id': False, 'close_reason': False,
        })
        if self.validation_method == 'esign':
            acks._sign_create_request()
        self.message_post(body=_("Reopened by %(user)s. Reason: %(reason)s. %(count)s request(s) are open again.",
                                 user=self.env.user.name, reason=reason, count=len(acks)))

    def _do_cancel(self, reason):
        for doc in self:
            if doc.state not in ('draft', 'circulation'):
                raise UserError(_("Only a draft or circulating document can be cancelled."))
            open_acks = doc.ack_ids.filtered(lambda a: a.state in OPEN_ACK_STATES)
            open_acks._sign_cancel()
            open_acks.sudo().write({'state': 'not_acknowledged', 'closure_note': reason})
            open_acks.sudo().activity_unlink(['mail.mail_activity_data_todo'])
            doc.with_context(policy_force_write=_FORCE).write({'state': 'cancelled', 'close_reason': reason})
            doc.message_post(body=_("Cancelled. Reason: %s", reason))

    def action_open_close_wizard(self):
        return self._open_close_wizard('force_close')

    def action_open_reopen_wizard(self):
        return self._open_close_wizard('reopen')

    def action_open_cancel_wizard(self):
        return self._open_close_wizard('cancel')

    def _open_close_wizard(self, mode):
        self.ensure_one()
        names = {'force_close': _('Force Close'), 'reopen': _('Reopen'), 'cancel': _('Cancel Document')}
        return {
            'type': 'ir.actions.act_window',
            'name': '%s: %s' % (names[mode], self.display_name),
            'res_model': 'policy.close.wizard',
            'view_mode': 'form',
            'target': 'new',
            'context': {'default_document_id': self.id, 'default_mode': mode},
        }

    def action_set_draft(self):
        for doc in self:
            if doc.state != 'cancelled':
                raise UserError(_("Only a cancelled document can go back to draft."))
            if doc.ack_ids:
                raise UserError(_("This document was already circulated; create a new version instead."))
            doc.with_context(policy_force_write=_FORCE).write({'state': 'draft', 'close_reason': False})

    def action_view_acknowledgements(self):
        self.ensure_one()
        action = self.env['ir.actions.act_window']._for_xml_id('hr_policy_circular.action_policy_acknowledgement')
        action['domain'] = [('document_id', '=', self.id)]
        action['context'] = {'default_document_id': self.id, 'search_default_group_state': 1}
        return action

    def action_create_logins(self):
        """Create portal logins for audience members who have no login but do have an email address."""
        self.ensure_one()
        acks = self.ack_ids.filtered(lambda a: a.state in OPEN_ACK_STATES)
        created, skipped = acks._create_portal_logins()
        return self._notify_user(_("Logins"), _("%(ok)s portal login(s) created and invited; %(ko)s employee(s) "
                                                "have no email address or already have a login.",
                                                ok=created, ko=skipped))

    # ------------------------------------------------------------------
    # register times: one time zone for the whole register (the company's), stated on it
    # ------------------------------------------------------------------
    def _register_tz(self):
        self.ensure_one()
        return self.company_id.partner_id.tz or self.env.user.tz or 'UTC'

    def _register_local(self, value):
        """A stored (UTC) datetime as a naive datetime in the register's time zone; False when empty."""
        if not value:
            return False
        return value.replace(tzinfo=pytz.utc).astimezone(pytz.timezone(self._register_tz())).replace(tzinfo=None)

    def _register_dt_text(self, value, empty='-'):
        local = self._register_local(value)
        return local.strftime('%d %b %Y %H:%M') if local else empty

    def action_export_register(self):
        self.ensure_one()
        return {
            'type': 'ir.actions.act_url',
            'url': '/policy/document/%d/register.xlsx' % self.id,
            'target': 'self',
        }

    def _notify_user(self, title, message, kind='success'):
        return {
            'type': 'ir.actions.client',
            'tag': 'display_notification',
            'params': {'title': title, 'message': message, 'type': kind, 'sticky': False},
        }

    # ------------------------------------------------------------------
    # Sign app (Enterprise) - the template built once per document
    # ------------------------------------------------------------------
    def _sign_item_vals(self, document, page):
        corner = self.company_id.policy_sign_corner or 'bottom_right'
        left = 0.06 if 'left' in corner else 0.58
        if 'top' in corner:
            y_sig, y_name, y_date = 0.04, 0.125, 0.16
        else:
            y_sig, y_name, y_date = 0.80, 0.885, 0.92
        role = self.env.ref('sign.sign_item_role_default')
        ref = self.env.ref
        return [
            {'document_id': document.id, 'type_id': ref('sign.sign_item_type_signature').id, 'responsible_id': role.id,
             'required': True, 'page': page, 'posX': left, 'posY': y_sig, 'width': 0.36, 'height': 0.075},
            {'document_id': document.id, 'type_id': ref('sign.sign_item_type_name').id, 'responsible_id': role.id,
             'required': True, 'page': page, 'posX': left, 'posY': y_name, 'width': 0.36, 'height': 0.028},
            {'document_id': document.id, 'type_id': ref('sign.sign_item_type_date').id, 'responsible_id': role.id,
             'required': True, 'page': page, 'posX': left, 'posY': y_date, 'width': 0.36, 'height': 0.028},
        ]

    def _sign_prepare_template(self):
        self.ensure_one()
        if not self.env['policy.acknowledgement']._sign_installed():
            return False
        Template = self.env['sign.template'].sudo()
        if self.sign_template_ref:
            template = Template.browse(self.sign_template_ref).exists()
            if template:
                return template
        raw = self._pdf_bytes()
        if not raw:
            raise UserError(_("Upload the PDF before circulating the document."))
        template = Template.create({'name': '%s %s' % (self.name, self.title)})
        attachment = self.env['ir.attachment'].sudo().create({
            'name': self.pdf_filename or ('%s.pdf' % self.name.replace('/', '-')),
            'raw': raw,
            'mimetype': 'application/pdf',
        })
        document = self.env['sign.document'].sudo().create({
            'attachment_id': attachment.id,
            'template_id': template.id,
            'sequence': 0,
        })
        page = 1
        if (self.company_id.policy_sign_page or 'last') == 'last':
            page = max(document.num_pages or 1, 1)
        self.env['sign.item'].sudo().create(self._sign_item_vals(document, page))
        self.with_context(policy_force_write=_FORCE).write({'sign_template_ref': template.id})
        return template

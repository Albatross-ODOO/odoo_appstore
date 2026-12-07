# -*- coding: utf-8 -*-
from urllib.parse import quote

from odoo import _, http
from odoo.exceptions import AccessError, MissingError, UserError
from odoo.http import request

from odoo.addons.portal.controllers.portal import CustomerPortal, pager as portal_pager

OPEN_STATES = ('pending', 'notified', 'viewed', 'overdue')


class PolicyPortal(CustomerPortal):
    """My Policies: the employee's own requests, inside the portal (portal users) or the website frame."""

    def _policy_domain(self):
        user = request.env.user
        return ['|', ('employee_id.user_id', '=', user.id), ('partner_id', '=', user.partner_id.id)]

    def _prepare_home_portal_values(self, counters):
        values = super()._prepare_home_portal_values(counters)
        Ack = request.env['policy.acknowledgement'].sudo()
        if 'policy_count' in counters:
            values['policy_count'] = Ack.search_count(self._policy_domain())
        if 'policy_pending_count' in counters:
            values['policy_pending_count'] = Ack.search_count(
                self._policy_domain() + [('state', 'in', OPEN_STATES), ('document_state', '=', 'circulation')])
        return values

    def _viewer_values(self, ack):
        pdf_url = '/policy/ack/%s/pdf' % ack.token
        return {
            'pdf_url': pdf_url,
            'viewer_url': '/web/static/lib/pdfjs/web/viewer.html?file=%s#pagemode=none' % quote(pdf_url, safe=''),
            'sign_link': '/policy/ack/%s/sign' % ack.token if ack.validation_method == 'esign' else None,
        }

    @http.route(['/my/policies', '/my/policies/page/<int:page>'], type='http', auth='user', website=True)
    def portal_my_policies(self, page=1, filterby=None, **kw):
        values = self._prepare_portal_layout_values()
        Ack = request.env['policy.acknowledgement'].sudo()
        searchbar_filters = {
            'pending': {'label': _('To acknowledge'), 'domain': [('state', 'in', OPEN_STATES), ('document_state', '=', 'circulation')]},
            'done': {'label': _('Acknowledged'), 'domain': [('state', '=', 'acknowledged')]},
            'all': {'label': _('All'), 'domain': []},
        }
        if filterby not in searchbar_filters:
            filterby = 'all'
        domain = self._policy_domain() + searchbar_filters[filterby]['domain']
        total = Ack.search_count(domain)
        pager = portal_pager(url='/my/policies', url_args={'filterby': filterby}, total=total, page=page, step=20)
        acks = Ack.search(domain, order='due_date desc, id desc', limit=20, offset=pager['offset'])
        pending = Ack.search_count(self._policy_domain() + searchbar_filters['pending']['domain'])
        values.update({
            'acks': acks,
            'pending_count': pending,
            'page_name': 'policies',
            'pager': pager,
            'default_url': '/my/policies',
            'searchbar_filters': searchbar_filters,
            'filterby': filterby,
        })
        return request.render('hr_policy_circular.portal_my_policies', values)

    @http.route(['/my/policies/<int:ack_id>'], type='http', auth='user', website=True)
    def portal_my_policy(self, ack_id, access_token=None, error=None, **kw):
        try:
            ack_sudo = self._document_check_access('policy.acknowledgement', ack_id, access_token)
        except (AccessError, MissingError):
            return request.redirect('/my')
        ack_sudo._mark_viewed('portal')
        values = {
            'ack': ack_sudo,
            'doc': ack_sudo.document_id,
            'page_name': 'policies',
            'error': {'tick': _("Please tick the declaration to acknowledge the document.")}.get(error, error),
        }
        values.update(self._viewer_values(ack_sudo))
        return request.render('hr_policy_circular.portal_my_policy', values)

    @http.route(['/my/policies/<int:ack_id>/acknowledge'], type='http', auth='user', methods=['POST'], website=True)
    def portal_acknowledge(self, ack_id, confirmed=None, comment=None, **kw):
        ack = request.env['policy.acknowledgement'].sudo().browse(ack_id).exists()
        user = request.env.user
        if not ack or not ack._is_for_user(user):
            return request.redirect('/my')
        if ack.validation_method == 'esign':
            return request.redirect('/policy/ack/%s/sign' % ack.token)
        if not confirmed:
            return request.redirect('/my/policies/%d?error=tick' % ack_id)
        try:
            ack._do_acknowledge(
                comment=(comment or '').strip() or None,
                ip=request.httprequest.remote_addr,
                user_agent=request.httprequest.user_agent.string if request.httprequest.user_agent else None,
                channel='portal' if user._is_portal() else 'web', ack_user=user)
        except UserError as err:
            return request.redirect('/my/policies/%d?error=%s' % (ack_id, quote(str(err))))
        return request.redirect('/my/policies/%d' % ack_id)

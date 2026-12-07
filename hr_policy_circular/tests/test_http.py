# -*- coding: utf-8 -*-
import base64
import re

from odoo import fields
from odoo.tests import HttpCase, tagged

from .common import MINIMAL_PDF

CSRF_RE = re.compile(r'name="csrf_token"\s+value="([^"]+)"')


@tagged('post_install', '-at_install')
class TestPolicyPages(HttpCase):
    """The personal link: login mode, secure-link mode with a code, the PDF route, the portal page."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        env = cls.env
        cls.company = env.company
        cls.company.write({'policy_channel_email': True, 'policy_channel_whatsapp': False, 'policy_channel_sms': False,
                           'policy_secure_link': False, 'policy_require_approval': False, 'policy_default_method': 'tick'})
        cls.hr_user = env['res.users'].with_context(no_reset_password=True).create({
            'name': 'Hema HR', 'login': 'pch_hema', 'email': 'hema@example.com', 'password': 'pch_hema_pw',
            'group_ids': [(6, 0, [env.ref('hr_policy_circular.group_policy_officer').id, env.ref('hr.group_hr_user').id])],
        })
        cls.alice_user = env['res.users'].with_context(no_reset_password=True).create({
            'name': 'Alice Ops', 'login': 'pch_alice', 'email': 'alice.h@example.com', 'password': 'pch_alice_pw',
            'group_ids': [(6, 0, [env.ref('base.group_user').id])]})
        cls.dept = env['hr.department'].create({'name': 'PCH Ops'})
        cls.alice = env['hr.employee'].create({'name': 'Alice Ops', 'user_id': cls.alice_user.id, 'department_id': cls.dept.id,
                                               'work_email': 'alice.h@example.com'})
        cls.bob = env['hr.employee'].create({'name': 'Bob Plant', 'department_id': cls.dept.id,
                                             'work_email': 'bob.h@example.com', 'mobile_phone': '+91 98765 00003'})
        cls.doc = env['policy.document'].with_user(cls.hr_user).create({
            'title': 'Safety Circular', 'type_id': env.ref('hr_policy_circular.type_circular').id,
            'pdf_file': base64.b64encode(MINIMAL_PDF).decode(), 'pdf_filename': 'safety.pdf',
            'summary': '<p>Helmets are mandatory in the plant.</p>',
            'department_ids': [(6, 0, [cls.dept.id])],
        })
        cls.doc.with_user(cls.hr_user)._action_circulate()
        cls.alice_ack = cls.doc.ack_ids.filtered(lambda a: a.employee_id == cls.alice)
        cls.bob_ack = cls.doc.ack_ids.filtered(lambda a: a.employee_id == cls.bob)

    def _csrf(self, html):
        match = CSRF_RE.search(html)
        self.assertTrue(match, "csrf token expected in the page")
        return match.group(1)

    def test_login_mode_redirects_anonymous_to_login(self):
        response = self.url_open('/policy/ack/%s' % self.bob_ack.token, allow_redirects=False)
        self.assertEqual(response.status_code, 303)
        self.assertIn('/web/login', response.headers.get('Location', ''))
        # the PDF is not served without identity
        response = self.url_open('/policy/ack/%s/pdf' % self.bob_ack.token)
        self.assertEqual(response.status_code, 404)

    def test_invalid_token_page(self):
        response = self.url_open('/policy/ack/not-a-real-token')
        self.assertEqual(response.status_code, 200)
        self.assertIn('This link is not valid', response.text)

    def test_internal_user_link_opens_document_page(self):
        self.authenticate('pch_alice', 'pch_alice_pw')
        response = self.url_open('/policy/ack/%s' % self.alice_ack.token, allow_redirects=False)
        self.assertEqual(response.status_code, 200, "a logged-in employee lands on the page itself")
        self.assertIn('Safety Circular', response.text)
        self.assertIn('Submit acknowledgement', response.text)
        self.assertIn('Helmets are mandatory', response.text)
        self.alice_ack.invalidate_recordset()
        self.assertEqual(self.alice_ack.state, 'viewed')
        # and acknowledges right there
        csrf = self._csrf(response.text)
        page = self.url_open('/policy/ack/%s/submit' % self.alice_ack.token, data={'confirmed': '1', 'csrf_token': csrf})
        self.assertIn('Thank you', page.text)
        self.assertIn('Back to my documents', page.text)
        self.alice_ack.invalidate_recordset()
        self.assertEqual(self.alice_ack.state, 'acknowledged')
        self.assertEqual(self.alice_ack.ack_channel, 'web')
        self.assertEqual(self.alice_ack.ack_user_id, self.alice_user)
        # Alice signed in, opening Bob's link
        response = self.url_open('/policy/ack/%s' % self.bob_ack.token)
        self.assertEqual(response.status_code, 200)
        self.assertIn('belongs to another employee', response.text)
        # sign-out is POST-only: the page must offer a form, and following it lands back on the login page
        self.assertIn('action="/web/session/logout" method="post"', response.text)
        csrf = self._csrf(response.text)
        response = self.url_open('/web/session/logout', data={'csrf_token': csrf, 'redirect': '/policy/ack/%s' % self.bob_ack.token},
                                 allow_redirects=False)
        self.assertEqual(response.status_code, 303)
        response = self.url_open('/policy/ack/%s' % self.bob_ack.token, allow_redirects=False)
        self.assertEqual(response.status_code, 303)
        self.assertIn('/web/login', response.headers.get('Location', ''))
        self.authenticate('pch_alice', 'pch_alice_pw')
        # Alice can fetch her own PDF, not Bob's
        self.assertEqual(self.url_open('/policy/ack/%s/pdf' % self.alice_ack.token).status_code, 200)
        self.assertEqual(self.url_open('/policy/ack/%s/pdf' % self.bob_ack.token).status_code, 404)

    def test_secure_link_with_code_then_tick(self):
        self.company.policy_secure_link = True
        # the done page shows the time in the employee's zone, else the company's
        self.bob_ack.employee_id.user_id.tz = False
        self.company.partner_id.tz = 'Asia/Kolkata'
        token = self.bob_ack.token
        page = self.url_open('/policy/ack/%s' % token)
        self.assertEqual(page.status_code, 200)
        self.assertIn('Send me the code', page.text)
        self.assertIn('value="email"', page.text)
        csrf = self._csrf(page.text)
        code_mails = [('model', '=', False), ('email_to', '=', self.bob_ack.employee_email),
                      ('subject', '=like', 'Your code to open %')]
        mails_before = self.env['mail.mail'].search(code_mails)
        page = self.url_open('/policy/ack/%s/code' % token, data={'channel': 'email', 'csrf_token': csrf})
        self.assertEqual(page.status_code, 200)
        self.assertIn('Enter it below', page.text)
        mail = (self.env['mail.mail'].search(code_mails) - mails_before)
        self.assertEqual(len(mail), 1)
        code = re.search(r'>\s*(\d{6})\s*<', mail.body_html).group(1)
        self.assertFalse([m for m in self.bob_ack.sudo().message_ids if code in (m.body or '')],
                         "the employee's code never shows in the request's chatter")
        # wrong code first
        csrf = self._csrf(page.text)
        page = self.url_open('/policy/ack/%s/verify' % token, data={'code': '000000', 'channel': 'email', 'csrf_token': csrf})
        self.assertIn('not right', page.text)
        csrf = self._csrf(page.text)
        page = self.url_open('/policy/ack/%s/verify' % token, data={'code': code, 'channel': 'email', 'csrf_token': csrf})
        self.assertEqual(page.status_code, 200)
        self.assertIn('Safety Circular', page.text)
        self.assertIn('Submit acknowledgement', page.text)
        self.assertIn('Helmets are mandatory', page.text)
        # the PDF is served now
        pdf = self.url_open('/policy/ack/%s/pdf' % token)
        self.assertEqual(pdf.status_code, 200)
        self.assertIn('application/pdf', pdf.headers['Content-Type'])
        self.assertTrue(pdf.content.startswith(b'%PDF'))
        # submit without the tick, then with it
        csrf = self._csrf(page.text)
        page = self.url_open('/policy/ack/%s/submit' % token, data={'comment': 'ok', 'csrf_token': csrf})
        self.assertIn('Please tick the declaration', page.text)
        csrf = self._csrf(page.text)
        page = self.url_open('/policy/ack/%s/submit' % token, data={'confirmed': '1', 'comment': 'Understood', 'csrf_token': csrf})
        self.assertEqual(page.status_code, 200)
        self.assertIn('Thank you', page.text)
        self.bob_ack.invalidate_recordset()
        self.assertEqual(self.bob_ack.state, 'acknowledged')
        self.assertEqual(self.bob_ack.ack_channel, 'link')
        self.assertEqual(self.bob_ack.ack_comment, 'Understood')
        self.assertTrue(self.bob_ack.ack_ip)
        self.assertEqual(self.bob_ack.ack_file_checksum, self.doc.pdf_checksum)
        # opening again shows the done page
        page = self.url_open('/policy/ack/%s' % token)
        self.assertIn('Your acknowledgement was recorded', page.text)
        self.assertIn('(Asia/Kolkata)', page.text, "the time is shown in the employee's or the company's time zone")

    def test_portal_user_flow(self):
        created, _skipped = self.bob_ack._create_portal_logins()
        self.assertEqual(created, 1)
        portal_user = self.env['res.users'].search([('login', '=', 'bob.h@example.com')])
        portal_user.write({'password': 'pch_bob_pw'})
        self.authenticate('bob.h@example.com', 'pch_bob_pw')
        # the personal link opens the page itself for a logged-in portal user too
        response = self.url_open('/policy/ack/%s' % self.bob_ack.token, allow_redirects=False)
        self.assertEqual(response.status_code, 200)
        self.assertIn('Submit acknowledgement', response.text)
        page = self.url_open('/my/policies')
        self.assertEqual(page.status_code, 200)
        self.assertIn('Safety Circular', page.text)
        self.assertIn('waiting for your acknowledgement', page.text)
        page = self.url_open('/my/policies/%d' % self.bob_ack.id)
        self.assertEqual(page.status_code, 200)
        self.assertIn('Submit acknowledgement', page.text)
        csrf = self._csrf(page.text)
        page = self.url_open('/my/policies/%d/acknowledge' % self.bob_ack.id, data={'confirmed': '1', 'csrf_token': csrf})
        self.assertEqual(page.status_code, 200)
        self.bob_ack.invalidate_recordset()
        self.assertEqual(self.bob_ack.state, 'acknowledged')
        self.assertEqual(self.bob_ack.ack_channel, 'portal')
        self.assertIn('Acknowledged', page.text)
        # Alice's request is not reachable for Bob
        response = self.url_open('/my/policies/%d' % self.alice_ack.id, allow_redirects=False)
        self.assertEqual(response.status_code, 303)

    def test_register_xlsx(self):
        self.authenticate('pch_hema', 'pch_hema_pw')
        response = self.url_open('/policy/document/%d/register.xlsx' % self.doc.id)
        self.assertEqual(response.status_code, 200)
        self.assertIn('spreadsheetml', response.headers['Content-Type'])
        self.assertTrue(response.content.startswith(b'PK'))
        # an employee is refused
        self.authenticate('pch_alice', 'pch_alice_pw')
        response = self.url_open('/policy/document/%d/register.xlsx' % self.doc.id)
        self.assertEqual(response.status_code, 403)

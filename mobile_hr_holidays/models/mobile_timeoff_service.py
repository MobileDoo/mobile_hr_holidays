"""Time Off on mobile: configuration of the generic record service + dashboard and pushes.

Customer modules extend the mobile behaviour by `_inherit`-ing
`mobile.timeoff.service` and overriding the `_mobile_*` hooks (see
`mobile.record.service`) — never by patching the controllers.
"""
import logging

from odoo import _, api, fields, models
from odoo.tools import float_round
from odoo.tools.translate import code_translations

_logger = logging.getLogger(__name__)


class MobileTimeoffService(models.AbstractModel):
    _name = 'mobile.timeoff.service'
    _inherit = 'mobile.record.service'
    _description = 'Mobile Time Off Service'

    _mobile_model = 'hr.leave'
    _mobile_feature = 'timeoff'
    _mobile_create_capability = 'request'
    _mobile_scope_capabilities = {'mine': 'request', 'to_approve': 'approve', 'team': 'team'}
    _mobile_approve_buttons = ('action_approve', 'action_validate')
    # Missing ones (other Odoo versions) are skipped.
    _mobile_core_field_names = [
        'employee_id',
        'holiday_status_id',
        'work_entry_type_id',  # Odoo 20: the type of a leave is a work entry type
        'request_date_from',
        'request_date_to',
        'request_unit_half',
        'request_date_from_period',
        'request_unit_hours',
        'request_hour_from',
        'request_hour_to',
        'name',
        'number_of_days',
        'duration_display',
        'state',
        'leave_type_request_unit',
        'leave_type_support_document',
        'work_entry_type_request_unit',
        'work_entry_type_support_document',
    ]
    _mobile_list_field_names = [
        'employee_id',
        'holiday_status_id',
        'work_entry_type_id',
        'request_date_from',
        'request_date_to',
        'date_from',
        'date_to',
        'duration_display',
        'number_of_days',
        'state',
        'can_approve',
    ]

    # ------------------------------------------------------------------
    # Hooks
    # ------------------------------------------------------------------

    @api.model
    def _mobile_duration_text(self, leave):
        """"3 ngày" / "3 days" in the reader's language.

        `hr.leave.duration_display` is stored in the language of whoever created the
        request, so a manager would read the employee's language. Same format and
        words as Odoo (hr_holidays' own translations).
        """
        unit = leave.work_entry_type_request_unit if 'work_entry_type_request_unit' in leave._fields else leave.leave_type_request_unit
        hours = unit == 'hour'
        amount = float_round(leave.number_of_hours if hours else leave.number_of_days,
                             precision_digits=2)
        word = 'hours' if hours else 'days'
        translations = code_translations.get_python_translations('hr_holidays', self.env.lang or 'en_US')
        # "1 day", not "1 days": the singular when the language has it (otherwise Odoo's plural word, as before).
        if amount == 1 and (word[:-1] in translations or not self.env.lang or self.env.lang.startswith('en')):
            word = word[:-1]
        return '%g %s' % (amount, translations.get(word, word))

    @api.model
    def _mobile_old_names(self, values):
        """Odoo 20 names the type of a leave `work_entry_type_id` (a work entry type): the app reads the names of the
        earlier versions, so the same values are also given under them."""
        for new, old in (('work_entry_type_id', 'holiday_status_id'),
                         ('work_entry_type_request_unit', 'leave_type_request_unit'),
                         ('work_entry_type_support_document', 'leave_type_support_document')):
            if new in values and old not in values:
                values[old] = values[new]

    @api.model
    def _serialize(self, record, extra=None):
        values = super()._serialize(record, extra)
        self._mobile_old_names(values)
        if 'duration_display' in values:
            values['duration_display'] = self._mobile_duration_text(record)
        return values

    @api.model
    def _mobile_spec(self, record=None, values=None):
        spec = super()._mobile_spec(record, values)
        self._mobile_old_names(spec.get('values', {}))
        # Saved request: stored text; a request being edited is recomputed by onchange in the reader's language.
        if record and values is None and 'duration_display' in spec.get('values', {}):
            spec['values']['duration_display'] = self._mobile_duration_text(record)
        return spec

    @api.model
    def _mobile_review_notes(self, leave):
        """For the approver of a waiting request: the balance left for that type, and who else in the department is
        off on those days (the two questions asked before saying yes)."""
        notes = super()._mobile_review_notes(leave)
        # Name, user and department as the directory shows them. An approver who is not an HR officer may not read
        # hr.employee itself: on Odoo 19 the department comes from the employee's version (contract data), and
        # reading it raised an access error that kept the head of a team from opening the request at all.
        employee = leave.employee_id.sudo()
        if leave.state not in ('confirm', 'validate1') or not employee or employee.user_id == self.env.user:
            return notes
        type_field = 'work_entry_type_id' if 'work_entry_type_id' in leave._fields else 'holiday_status_id'
        leave_type = leave[type_field]
        try:
            with self.env.cr.savepoint():
                data = self.env[leave_type._name].with_context(
                    employee_id=employee.id, allowed_company_ids=self.env.companies.ids,
                ).get_allocation_data_request()
                info = next((i for _n, i, required, type_id in data if type_id == leave_type.id and required == 'yes'), None)
                if info:
                    left = float_round(info.get('virtual_remaining_leaves', 0), precision_digits=2)
                    hours = info.get('request_unit') == 'hour'
                    args = {'left': '%g' % left, 'type': leave_type.name}
                    text = (_('%(type)s: %(left)s hours left after this request', **args) if hours
                            else _('%(type)s: %(left)s days left after this request', **args))
                    notes.append({'icon': 'scale-balance', 'text': text, 'tone': 'warn' if left < 0 else 'neutral'})
        except Exception:  # a balance that cannot be computed must not hide the request
            _logger.exception('mobile_hr_holidays: no balance for leave %s', leave.id)
        if employee.department_id and leave.date_from and leave.date_to:
            # The requests the approver may read (record rules apply); the department stored on the request itself.
            others = self.env['hr.leave'].search([
                ('id', '!=', leave.id), ('employee_id', '!=', employee.id),
                ('department_id', '=', employee.department_id.id),
                ('state', 'in', ('confirm', 'validate1', 'validate')),
                ('date_from', '<', leave.date_to), ('date_to', '>', leave.date_from),
            ])
            names = others.sudo().mapped('employee_id.name')
            if names:
                shown = ', '.join(names[:3]) + (' +%d' % (len(names) - 3) if len(names) > 3 else '')
                notes.append({'icon': 'account-group-outline', 'tone': 'warn',
                              'text': _('Also off in %(dept)s: %(names)s', dept=employee.department_id.name, names=shown)})
            else:
                notes.append({'icon': 'account-group-outline', 'tone': 'good',
                              'text': _('No one else in %(dept)s is off on these days', dept=employee.department_id.name)})
        return notes

    @api.model
    def _mobile_buttons(self, record, buttons):
        """The final approval is "Validate" in Odoo's time off form; the list says "To approve" and the other approval
        button says "Approve": on a phone the same step carries one name."""
        for button in buttons:
            if button.get('name') == 'action_validate':
                button['label'] = _('Approve')
        return super()._mobile_buttons(record, buttons)

    @api.model
    def _mobile_new_context(self):
        employee = self.env.user.employee_id
        return {'default_employee_id': employee.id} if employee else {}

    @api.model
    def _mobile_domain(self, scope, params):
        employee = self.env.user.employee_id
        if scope == 'mine':
            return [('employee_id', '=', employee.id)] if employee else [('id', '=', 0)]
        if scope == 'to_approve':
            states = ['confirm', 'validate1']
            if self.env.user.has_group('hr_holidays.group_hr_holidays_user'):
                return [('state', 'in', states)]
            if self.env.user.has_group('hr_holidays.group_hr_holidays_responsible'):
                return [('state', 'in', states), ('employee_id.leave_manager_id', '=', self.env.uid)]
            return [('id', '=', 0)]
        if scope == 'team':
            if not employee:
                return [('id', '=', 0)]
            employee = employee.sudo()  # own department and manager, not readable on hr.employee without HR rights (19)
            domain = [('state', 'in', ['confirm', 'validate1', 'validate'])]
            if employee.department_id:
                domain.append(('employee_id.department_id', '=', employee.department_id.id))
            else:
                domain.append(('employee_id.parent_id', '=', employee.parent_id.id or employee.id))
            return domain
        return super()._mobile_domain(scope, params)

    @api.model
    def _mobile_order(self, scope):
        return 'date_from asc' if scope == 'team' else 'date_from desc, id desc'

    @api.model
    def _mobile_on_state_change(self, leave, old_state, new_state):
        """Push the employee when their request is decided.

        Approvers are notified by mobile_connector's generic activity push
        (hr_holidays schedules an approval activity for the right person).
        """
        user = leave.employee_id.user_id
        if not user or user == self.env.user or new_state not in ('validate', 'refuse'):
            return
        title, body = self._mobile_push_text(leave, new_state)
        self.env['mobile.push.message']._enqueue(user, title, body, {
            'type': 'timeoff',
            'model': 'hr.leave',
            'res_id': leave.id,
            'state': new_state,
        })

    @api.model
    def _mobile_push_text(self, leave, state):
        leave = leave.with_context(lang=leave.employee_id.user_id.lang)
        period = self.with_context(lang=leave.env.lang)._mobile_duration_text(leave)
        dates = fields.Date.to_string(leave.request_date_from) if leave.request_date_from else ''
        # Odoo 20: the type of a leave is a work entry type.
        leave_type = leave.work_entry_type_id if 'work_entry_type_id' in leave._fields else leave.holiday_status_id
        if state == 'validate':
            return _('Time off approved'), f'{leave_type.name} · {dates} · {period}'
        return _('Time off refused'), f'{leave_type.name} · {dates} · {period}'

    # ------------------------------------------------------------------
    # Dashboard
    # ------------------------------------------------------------------

    @api.model
    def _mobile_dashboard_version(self):
        """Balances depend on allocations too, not only on leaves."""
        api_model = self.env['mobile.api']
        parts = [self._mobile_list_version('mine'), self._mobile_list_version('to_approve')]
        employee = self.env.user.employee_id
        if employee:
            parts.append(api_model._mobile_domain_version('hr.leave.allocation', [('employee_id', '=', employee.id)]))
        return '|'.join(parts)

    @api.model
    def _mobile_dashboard(self):
        user = self.env.user
        employee = user.employee_id
        balances = []
        if employee:
            try:
                # Odoo 20: the types of leave are work entry types.
                type_model = 'hr.leave.type' if 'hr.leave.type' in self.env else 'hr.work.entry.type'
                data = self.env[type_model].with_context(
                    employee_id=employee.id,
                    allowed_company_ids=self.env.companies.ids,
                ).get_allocation_data_request()
                for name, info, requires_allocation, type_id in data:
                    balances.append({
                        'leave_type_id': type_id,
                        'name': name,
                        'requires_allocation': requires_allocation == 'yes',
                        'unit': info.get('request_unit'),
                        'max_leaves': info.get('max_leaves', 0),
                        'leaves_taken': info.get('leaves_taken', 0),
                        'leaves_requested': info.get('leaves_requested', 0),
                        'remaining_leaves': info.get('remaining_leaves', 0),
                        'virtual_remaining_leaves': info.get('virtual_remaining_leaves', 0),
                        'expire': info.get('closest_allocation_expire') or False,
                    })
            except Exception:  # never break the dashboard because of balance computation
                _logger.exception('mobile_hr_holidays: cannot compute allocation data')

        today = fields.Date.context_today(self)
        upcoming = self.env['hr.leave'].search([
            ('employee_id', '=', employee.id),
            ('state', 'in', ['confirm', 'validate1', 'validate']),
            ('date_to', '>=', fields.Datetime.to_string(fields.Datetime.now())),
        ], order='date_from asc', limit=5) if employee else self.env['hr.leave']
        to_approve = self.env['hr.leave'].search_count(self._mobile_domain('to_approve', {}))
        return {
            'employee': [employee.id, employee.name] if employee else False,
            'balances': balances,
            'upcoming': [self._serialize(leave) for leave in upcoming],
            'to_approve_count': to_approve,
            'is_officer': user.has_group('hr_holidays.group_hr_holidays_user'),
            'is_approver': user.has_group('hr_holidays.group_hr_holidays_responsible'),
            'today': fields.Date.to_string(today),
            'state_selection': self._state_selection(),
            'version': self._mobile_dashboard_version(),
        }

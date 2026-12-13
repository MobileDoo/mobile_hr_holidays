from odoo import api, models


class MobileMenuService(models.AbstractModel):
    _inherit = 'mobile.menu.service'

    @api.model
    def _row_title(self, record):
        """A time off request reads "Do Thi Lan · 3 days", not Odoo's "Do Thi Lan on Paid Time Off: 3 days"."""
        if record._name == 'hr.leave' and record.employee_id:
            duration = self.env['mobile.timeoff.service']._mobile_duration_text(record)
            return f'{record.employee_id.name} · {duration}'
        return super()._row_title(record)

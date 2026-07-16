import unittest
from pathlib import Path


class GrowthNavTests(unittest.TestCase):
    def test_growth_nav_items_are_clickable_links(self):
        template = Path("templates/base.html").read_text()

        for endpoint in ("packages", "agent_program", "loans"):
            self.assertIn(f"url_for('{endpoint}')", template)

        self.assertNotIn("nav-link locked", template)
        self.assertNotIn("<small>Soon</small>", template)

    def test_growth_routes_have_templates(self):
        app_source = Path("app.py").read_text()

        expected_routes = {
            '@app.route("/packages", methods=["GET", "POST"])': '"packages.html"',
            '@app.route("/agent-program", methods=["GET", "POST"])': '"agent_program.html"',
            '@app.route("/loans", methods=["GET", "POST"])': '"Loans.html"',
        }

        for route, template in expected_routes.items():
            self.assertIn(route, app_source)
            self.assertIn(template, app_source)

    def test_growth_forms_post_to_flask_routes(self):
        expected_forms = {
            "templates/packages.html": 'action="{{ url_for(\'packages\') }}" method="POST"',
            "templates/agent_program.html": 'action="{{ url_for(\'agent_program\') }}" method="POST"',
            "templates/Loans.html": 'action="{{ url_for(\'loans\') }}" method="POST"',
        }

        for template_path, form_signature in expected_forms.items():
            self.assertIn(form_signature, Path(template_path).read_text())

    def test_trust_and_policy_links_are_visible(self):
        base_template = Path("templates/base.html").read_text()
        auth_template = Path("templates/form2.html").read_text()
        app_source = Path("app.py").read_text()

        for endpoint in ("trust_center", "terms", "privacy", "contact"):
            self.assertIn(f"url_for('{endpoint}')", base_template + auth_template)

        for route in ('"/trust"', '"/terms"', '"/privacy"', '"/contact"'):
            self.assertIn(route, app_source)

    def test_financial_pages_show_review_disclosures(self):
        for template_path in ("templates/packages.html", "templates/agent_program.html", "templates/Loans.html"):
            template = Path(template_path).read_text()
            self.assertIn("review-note", template)

    def test_mpesa_network_errors_are_retried_and_user_friendly(self):
        app_source = Path("app.py").read_text()

        self.assertIn('"MPESA_MAX_RETRIES"', app_source)
        self.assertIn("for attempt in range(1, max_retries + 1):", app_source)
        self.assertIn("M-PESA is temporarily unreachable", app_source)
        self.assertNotIn('raise RuntimeError(f"M-PESA network error: {exc.reason}")', app_source)


if __name__ == "__main__":
    unittest.main()

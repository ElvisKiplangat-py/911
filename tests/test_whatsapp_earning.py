import atexit
import os
import re
import tempfile
import time
import unittest
from datetime import datetime, timedelta, timezone
from flask import g


# These tests use a disposable SQLite file and never open the configured database.
test_db_fd, test_db_path = tempfile.mkstemp(prefix="skyview-whatsapp-", suffix=".db")
os.close(test_db_fd)
os.environ["DATABASE_URL"] = f"sqlite:///{test_db_path}"
os.environ["APP_ENV"] = "development"
os.environ["AUTO_CREATE_TABLES"] = "true"
os.environ["SECRET_KEY"] = "whatsapp-earning-test-secret"

from app import (  # noqa: E402
    AgentApplication,
    PackagePurchase,
    Payment,
    PACKAGE_OPTIONS,
    WHATSAPP_EARN_PACKAGES,
    TaskOffer,
    TaskSubmission,
    User,
    UserRole,
    app,
    db,
    eat_day_utc_bounds,
    task_offer_capacity,
    utc_now_naive,
    upgrade_local_sqlite_task_pass_daily_rewards,
    upgrade_local_sqlite_whatsapp_task_columns,
    wallet_summary_for_user,
    whatsapp_agent_withdrawal_gate_for_user,
)


def cleanup_test_database():
    with app.app_context():
        db.engine.dispose()
    if os.path.exists(test_db_path):
        os.unlink(test_db_path)


atexit.register(cleanup_test_database)


class WhatsAppEarningTests(unittest.TestCase):
    def setUp(self):
        self.app_context = app.app_context()
        self.app_context.push()
        db.drop_all()
        db.create_all()

        self.member = User("WhatsApp Member", "whatsapp-member@example.test", "test-hash")
        self.member.country_code = "KE"
        self.admin = User("WhatsApp Admin", "whatsapp-admin@example.test", "test-hash")
        self.admin.country_code = "KE"
        db.session.add_all([self.member, self.admin])
        db.session.flush()
        self.member_id = self.member.id
        self.admin_id = self.admin.id
        db.session.add(UserRole(user_id=self.admin_id, role_name="admin"))
        db.session.add(Payment(
            user_id=self.member_id,
            phone="254700000001",
            amount=3000,
            payment_type="wallet_deposit",
            status="paid",
            provider_reference="TEST-WA-DEPOSIT-1",
        ))
        db.session.commit()

        app.config["DISPLAY_KES_PER_USD"] = "150"
        self.member_client = self._login_client(self.member_id)
        self.admin_client = self._login_client(self.admin_id, admin=True)

    def tearDown(self):
        db.session.remove()
        db.drop_all()
        self.app_context.pop()

    @staticmethod
    def _login_client(user_id, admin=False):
        client = app.test_client()
        with client.session_transaction() as session:
            session["_user_id"] = str(user_id)
            session["_fresh"] = True
            session["csrf_token"] = f"csrf-{user_id}"
            if admin:
                session["control_center_user_id"] = str(user_id)
                session["control_center_authenticated_at"] = time.time()
        return client

    def _purchase_whatsapp_tier(self, package="whatsapp-quantum"):
        return self._request(self.member_client, "post", "/whatsapp-earn", data={
            "action": "purchase_whatsapp_package",
            "package": package,
            "confirm_purchase": "yes",
            "csrf_token": f"csrf-{self.member_id}",
        })

    def _publish_whatsapp_campaign(self, budget=1000, package="whatsapp-quantum"):
        return self._request(self.admin_client, "post", "/control-center/tasks", data={
            "csrf_token": f"csrf-{self.admin_id}",
            "title": "Post the company profile",
            "task_type": "whatsapp_views",
            "package_key": package,
            "target_country": "KE",
            "audience": "all_members",
            "description": "Share the published company profile as a WhatsApp status.",
            "instructions": "Post the image and link, then submit a screenshot of the view count.",
            "destination_url": "https://example.test/company",
            "promo_image_url": "https://example.test/company.png",
            "budget_amount": str(budget),
        })

    @staticmethod
    def _request(client, method, *args, **kwargs):
        # The test holds an app context across requests; clear Flask-Login's
        # cached user so each separate test client loads its own session.
        g.pop("_login_user", None)
        return getattr(client, method)(*args, **kwargs)

    def test_member_purchase_publish_manual_review_budget_and_withdrawal_gates(self):
        self.assertEqual(
            [(item["name"], item["price"]) for item in WHATSAPP_EARN_PACKAGES.values()],
            [("Dominance", 7000), ("Compliance", 4000), ("Quantum", 2000)],
        )
        locked_page = self._request(self.member_client, "get", "/whatsapp-earn")
        self.assertEqual(locked_page.status_code, 200)
        self.assertIn(b"WhatsApp campaigns are locked", locked_page.data)

        self.assertEqual(self._purchase_whatsapp_tier().status_code, 302)
        purchase = PackagePurchase.query.filter_by(
            user_id=self.member_id,
            package_key="whatsapp-quantum",
        ).one()
        self.assertEqual(purchase.amount, 2000)
        self.assertEqual(wallet_summary_for_user(self.member_id)["pass_purchase_balance"], 1000)

        self.assertEqual(self._publish_whatsapp_campaign(budget=600).status_code, 302)
        campaign = TaskOffer.query.filter_by(task_type="whatsapp_views").one()
        self.assertEqual(campaign.reward_amount, 100)
        self.assertEqual(self._request(self.admin_client, "get", "/control-center/tasks").status_code, 200)
        member_page = self._request(self.member_client, "get", "/whatsapp-earn")
        self.assertEqual(member_page.status_code, 200)
        self.assertIn(b"Post the company profile", member_page.data)
        self.assertNotIn(b"KES KES", member_page.data)

        too_many_views = self._request(self.member_client, "post", f"/tasks/{campaign.id}/submit", data={
            "csrf_token": f"csrf-{self.member_id}",
            "claimed_view_count": "7",
            "proof_url": "https://example.test/view-proof.png",
            "proof": "The status was posted today and has this view count.",
        })
        self.assertEqual(too_many_views.status_code, 302)
        self.assertEqual(TaskSubmission.query.count(), 0)

        submitted = self._request(self.member_client, "post", f"/tasks/{campaign.id}/submit", data={
            "csrf_token": f"csrf-{self.member_id}",
            "claimed_view_count": "5",
            "proof_url": "https://example.test/view-proof.png",
            "proof": "The status was posted today and has this view count.",
        })
        self.assertEqual(submitted.status_code, 302)
        submission = TaskSubmission.query.one()
        self.assertEqual(submission.status, "pending")
        self.assertEqual(submission.reward_amount, 500)
        self.assertEqual(task_offer_capacity(campaign)["remaining"], 1)

        reviewed = self._request(self.admin_client, "post",
            f"/control-center/tasks/submissions/{submission.id}/review",
            data={
                "csrf_token": f"csrf-{self.admin_id}",
                "decision": "approved",
                "verified_view_count": "4",
            },
        )
        self.assertEqual(reviewed.status_code, 302)
        db.session.refresh(submission)
        self.assertEqual(submission.status, "approved")
        self.assertEqual(submission.claimed_view_count, 5)
        self.assertEqual(submission.verified_view_count, 4)
        self.assertEqual(submission.reward_amount, 400)
        self.assertIsNotNone(submission.reward_credited_at)
        self.assertEqual(wallet_summary_for_user(self.member_id)["task_credits"], 400)
        self.assertEqual(task_offer_capacity(campaign)["spent"], 400)

        self.assertEqual(task_offer_capacity(campaign)["remaining"], 2)
        self.assertTrue(whatsapp_agent_withdrawal_gate_for_user(self.member_id)["required"])

        withdrawal = self._request(self.member_client, "post", "/withdrawals", data={
            "csrf_token": f"csrf-{self.member_id}",
        })
        self.assertEqual(withdrawal.status_code, 302)
        self.assertIn("/agent-program", withdrawal.headers["Location"])

        db.session.add(UserRole(user_id=self.member_id, role_name="agent"))
        db.session.commit()
        self.assertFalse(whatsapp_agent_withdrawal_gate_for_user(self.member_id)["required"])
        gated_withdrawal = self._request(self.member_client, "post", "/withdrawals", data={
            "csrf_token": f"csrf-{self.member_id}",
        })
        self.assertEqual(gated_withdrawal.status_code, 302)
        self.assertIn("/recharge", gated_withdrawal.headers["Location"])

        recharge = Payment(
            user_id=self.member_id,
            phone="254700000001",
            amount=2200,
            payment_type="wallet_deposit",
            status="paid",
            provider_reference="TEST-WA-DEPOSIT-2",
            created_at=purchase.created_at + timedelta(seconds=1),
            updated_at=purchase.created_at + timedelta(seconds=1),
        )
        db.session.add(recharge)
        db.session.commit()
        self.assertFalse(self._request(self.member_client, "post", "/withdrawals", data={
            "csrf_token": f"csrf-{self.member_id}",
        }).headers["Location"].endswith("/recharge"))

    def test_insufficient_wallet_funds_guide_to_recharge_and_resume_selected_tier(self):
        page = self._request(self.member_client, "get", "/whatsapp-earn")
        self.assertEqual(page.status_code, 200)
        page_html = page.get_data(as_text=True)
        dominance_button = re.search(r"<button[^>]*>Buy Dominance[^<]*</button>", page_html)
        self.assertIsNotNone(dominance_button)
        self.assertNotIn("disabled", dominance_button.group(0))

        purchase_response = self._request(self.member_client, "post", "/whatsapp-earn", data={
            "action": "purchase_whatsapp_package",
            "package": "whatsapp-dominance",
            "confirm_purchase": "yes",
            "csrf_token": f"csrf-{self.member_id}",
        })
        self.assertEqual(purchase_response.status_code, 302)
        self.assertIn("/recharge?resume_whatsapp_package=whatsapp-dominance", purchase_response.location)
        self.assertEqual(PackagePurchase.query.filter_by(user_id=self.member_id).count(), 0)

        recharge_page = self._request(self.member_client, "get", purchase_response.location)
        self.assertEqual(recharge_page.status_code, 200)
        self.assertIn(b"Recharge to buy WhatsApp Dominance", recharge_page.data)
        self.assertIn(b"KES 4,000 more", recharge_page.data)
        self.assertIn(b"resume_package=whatsapp-dominance", recharge_page.data)

        confirmed_recharge = Payment(
            user_id=self.member_id,
            phone="254700000001",
            amount=4000,
            payment_type="wallet_deposit",
            status="paid",
            provider_reference="TEST-WA-TIER-RECHARGE",
        )
        db.session.add(confirmed_recharge)
        db.session.commit()
        success_page = self._request(
            self.member_client,
            "get",
            f"/payments/{confirmed_recharge.id}/success",
        )
        self.assertEqual(success_page.status_code, 200)
        self.assertIn(b"Continue to buy Dominance", success_page.data)

        resume_page = self._request(
            self.member_client,
            "get",
            "/whatsapp-earn?resume_package=whatsapp-dominance",
        )
        self.assertEqual(resume_page.status_code, 200)
        self.assertIn(b"Finish this purchase", resume_page.data)
        purchase_response = self._request(self.member_client, "post", "/whatsapp-earn", data={
            "action": "purchase_whatsapp_package",
            "package": "whatsapp-dominance",
            "confirm_purchase": "yes",
            "csrf_token": f"csrf-{self.member_id}",
        })
        self.assertEqual(purchase_response.status_code, 302)
        self.assertEqual(
            PackagePurchase.query.filter_by(
                user_id=self.member_id,
                package_key="whatsapp-dominance",
            ).one().amount,
            7000,
        )
        with self.member_client.session_transaction() as member_session:
            self.assertNotIn("whatsapp_purchase_resume_package", member_session)

    def test_all_inclusive_unlocks_whatsapp_without_second_charge(self):
        db.session.add(Payment(
            user_id=self.member_id,
            phone="254700000001",
            amount=20000,
            payment_type="wallet_deposit",
            status="paid",
            provider_reference="TEST-WA-DEPOSIT-ALL-INCLUSIVE",
        ))
        db.session.commit()

        response = self._request(self.member_client, "post", "/all-inclusive", data={
            "confirm_purchase": "yes",
            "csrf_token": f"csrf-{self.member_id}",
        })
        self.assertEqual(response.status_code, 302)
        purchase = PackagePurchase.query.filter_by(
            user_id=self.member_id,
            package_key="all-inclusive",
        ).one()
        self.assertEqual(purchase.amount, 20000)
        whatsapp_page = self._request(self.member_client, "get", "/whatsapp-earn")
        self.assertEqual(whatsapp_page.status_code, 200)
        self.assertIn(b"Included in All-Inclusive", whatsapp_page.data)

        tier_response = self._purchase_whatsapp_tier()
        self.assertEqual(tier_response.status_code, 302)
        self.assertEqual(
            PackagePurchase.query.filter_by(user_id=self.member_id).count(),
            1,
        )
        self.assertEqual(self._request(self.member_client, "get", "/agent-program").status_code, 200)

    def test_regular_task_pass_does_not_unlock_whatsapp_campaigns(self):
        self.member.selected_task_package_key = "whatsapp-earn"
        db.session.add(PackagePurchase(
            user_id=self.member_id,
            package_key="whatsapp-earn",
            package_name=PACKAGE_OPTIONS["whatsapp-earn"]["name"],
            amount=PACKAGE_OPTIONS["whatsapp-earn"]["price"],
        ))
        db.session.add(Payment(
            user_id=self.member_id,
            phone="254700000001",
            amount=2000,
            payment_type="wallet_deposit",
            status="paid",
            provider_reference="TEST-WA-REGULAR-PASS-DEPOSIT",
        ))
        campaign = TaskOffer(
            title="WhatsApp tier-only campaign",
            task_type="whatsapp_views",
            description="Share this campaign as a WhatsApp status.",
            instructions="Post the profile and submit screenshot evidence.",
            package_key="whatsapp-quantum",
            target_country="KE",
            destination_url="https://example.test/company",
            promo_image_url="https://example.test/company.png",
            reward_amount=100,
            budget_amount=1000,
            status="active",
        )
        db.session.add(campaign)
        db.session.commit()

        page = self._request(self.member_client, "get", "/whatsapp-earn")
        self.assertEqual(page.status_code, 200)
        self.assertIn(b"WhatsApp campaigns are locked", page.data)
        self.assertNotIn(b"WhatsApp tier-only campaign", page.data)
        submit_response = self._request(
            self.member_client,
            "post",
            f"/tasks/{campaign.id}/submit",
            data={
                "csrf_token": f"csrf-{self.member_id}",
                "claimed_view_count": "1",
                "proof_url": "https://example.test/view-proof.png",
                "proof": "I posted the campaign and captured its current view count.",
            },
        )
        self.assertEqual(submit_response.status_code, 302)
        self.assertEqual(TaskSubmission.query.count(), 0)

        self.assertEqual(
            self._request(self.member_client, "post", "/whatsapp-earn", data={
                "action": "purchase_whatsapp_package",
                "package": "whatsapp-quantum",
                "confirm_purchase": "yes",
                "csrf_token": f"csrf-{self.member_id}",
            }).status_code,
            302,
        )
        unlocked_page = self._request(self.member_client, "get", "/whatsapp-earn")
        self.assertIn(b"WhatsApp tier-only campaign", unlocked_page.data)

        self.assertEqual(
            self._publish_whatsapp_campaign(package="whatsapp-earn").status_code,
            200,
        )
        self.assertEqual(TaskOffer.query.filter_by(task_type="whatsapp_views").count(), 1)

    def test_legacy_whatsapp_campaigns_are_mapped_to_standalone_tiers(self):
        legacy_offers = [
            TaskOffer(
                title=f"Legacy WhatsApp campaign {index}",
                task_type="whatsapp_views",
                description="Share this campaign as a WhatsApp status.",
                instructions="Post the profile and submit screenshot evidence.",
                package_key=package_key,
                target_country="KE",
                destination_url="https://example.test/company",
                promo_image_url="https://example.test/company.png",
                reward_amount=100,
                budget_amount=1000,
                status="active",
            )
            for index, package_key in enumerate(
                ("whatsapp-earn", "authorized-agent", "investment-plan"),
                start=1,
            )
        ]
        regular_offer = TaskOffer(
            title="Regular task remains on its regular pass",
            task_type="survey",
            description="Complete this regular task.",
            instructions="Submit the requested details.",
            package_key="whatsapp-earn",
            target_country="KE",
            reward_amount=100,
            budget_amount=100,
            status="active",
        )
        db.session.add_all([*legacy_offers, regular_offer])
        db.session.commit()

        upgrade_local_sqlite_whatsapp_task_columns()
        db.session.expire_all()
        self.assertEqual(
            [db.session.get(TaskOffer, offer.id).package_key for offer in legacy_offers],
            ["whatsapp-quantum", "whatsapp-compliance", "whatsapp-dominance"],
        )
        self.assertEqual(db.session.get(TaskOffer, regular_offer.id).package_key, "whatsapp-earn")

    def test_regular_pass_prices_daily_rates_and_one_reward_per_nairobi_day(self):
        self.assertEqual(
            [(item["price"], item["reward"]) for item in PACKAGE_OPTIONS.values()],
            [(2000, 100), (5000, 250), (7000, 350)],
        )
        self.member.selected_task_package_key = "whatsapp-earn"
        db.session.add(PackagePurchase(
            user_id=self.member_id,
            package_key="whatsapp-earn",
            package_name=PACKAGE_OPTIONS["whatsapp-earn"]["name"],
            amount=2000,
        ))
        offers = [
            TaskOffer(
                title=f"Daily task {index}",
                task_type="survey",
                description="Complete a short survey and provide the requested details.",
                instructions="Complete the survey and describe what you submitted.",
                package_key="whatsapp-earn",
                target_country="KE",
                reward_amount=100,
                budget_amount=100,
                status="active",
            )
            for index in range(1, 4)
        ]
        db.session.add_all(offers)
        db.session.commit()

        package_page = self._request(self.member_client, "get", "/packages")
        self.assertEqual(package_page.status_code, 200)
        self.assertIn(b"KES 2,000", package_page.data)
        self.assertIn(b"per approved task per day", package_page.data)
        rewards_page = self._request(self.member_client, "get", "/rewards")
        self.assertEqual(rewards_page.status_code, 200)
        self.assertIn(b"KES 5,000", rewards_page.data)
        self.assertIn(b"per Nairobi day", rewards_page.data)
        support_page = self._request(self.member_client, "get", "/support")
        self.assertEqual(support_page.status_code, 200)
        self.assertIn(b"KES 7,000", support_page.data)

        first_response = self._request(
            self.member_client,
            "post",
            f"/tasks/{offers[0].id}/submit",
            data={
                "csrf_token": f"csrf-{self.member_id}",
                "proof": "I completed the survey and submitted the requested details.",
            },
        )
        self.assertEqual(first_response.status_code, 302)
        first_submission = TaskSubmission.query.filter_by(task_id=offers[0].id).one()
        self.assertEqual(first_submission.reward_amount, 100)
        self.assertEqual(first_submission.status, "pending")

        blocked_response = self._request(
            self.member_client,
            "post",
            f"/tasks/{offers[1].id}/submit",
            data={
                "csrf_token": f"csrf-{self.member_id}",
                "proof": "I completed another survey and submitted the requested details.",
            },
        )
        self.assertEqual(blocked_response.status_code, 302)
        self.assertEqual(TaskSubmission.query.count(), 1)

        review_response = self._request(
            self.admin_client,
            "post",
            f"/control-center/tasks/submissions/{first_submission.id}/review",
            data={
                "csrf_token": f"csrf-{self.admin_id}",
                "decision": "approved",
            },
        )
        self.assertEqual(review_response.status_code, 302)
        db.session.refresh(first_submission)
        self.assertEqual(first_submission.status, "approved")
        self.assertEqual(first_submission.reward_amount, 100)
        self.assertEqual(wallet_summary_for_user(self.member_id)["task_credits"], 100)

        second_blocked_response = self._request(
            self.member_client,
            "post",
            f"/tasks/{offers[2].id}/submit",
            data={
                "csrf_token": f"csrf-{self.member_id}",
                "proof": "I completed a third survey and submitted the requested details.",
            },
        )
        self.assertEqual(second_blocked_response.status_code, 302)
        self.assertEqual(TaskSubmission.query.count(), 1)

        prior_day_offer = TaskOffer(
            title="Prior day task",
            task_type="survey",
            description="Complete a short survey and provide the requested details.",
            instructions="Complete the survey and describe what you submitted.",
            package_key="whatsapp-earn",
            target_country="KE",
            reward_amount=100,
            budget_amount=100,
            status="active",
        )
        db.session.add(prior_day_offer)
        db.session.flush()
        prior_day_submission = TaskSubmission(
            task_id=prior_day_offer.id,
            user_id=self.member_id,
            proof="This task was submitted on the previous Nairobi day.",
            reward_amount=100,
            status="pending",
            submitted_at=utc_now_naive() - timedelta(days=1),
        )
        db.session.add(prior_day_submission)
        db.session.commit()
        same_credit_day_review = self._request(
            self.admin_client,
            "post",
            f"/control-center/tasks/submissions/{prior_day_submission.id}/review",
            data={
                "csrf_token": f"csrf-{self.admin_id}",
                "decision": "approved",
            },
        )
        self.assertEqual(same_credit_day_review.status_code, 302)
        db.session.refresh(prior_day_submission)
        self.assertEqual(prior_day_submission.status, "pending")

    def test_daily_reward_window_uses_nairobi_midnight(self):
        start, end = eat_day_utc_bounds(
            datetime(2026, 10, 23, 20, 59, 59, tzinfo=timezone.utc)
        )
        self.assertEqual(start, datetime(2026, 10, 22, 21, 0))
        self.assertEqual(end, datetime(2026, 10, 23, 21, 0))

    def test_local_reward_migration_updates_offers_and_pending_not_approved_history(self):
        pending_offer = TaskOffer(
            title="Legacy pending task",
            task_type="survey",
            description="Complete a short survey and provide the requested details.",
            instructions="Complete the survey and describe what you submitted.",
            package_key="whatsapp-earn",
            reward_amount=450,
            budget_amount=900,
        )
        approved_offer = TaskOffer(
            title="Legacy approved task",
            task_type="survey",
            description="Complete a short survey and provide the requested details.",
            instructions="Complete the survey and describe what you submitted.",
            package_key="whatsapp-earn",
            reward_amount=450,
            budget_amount=900,
        )
        db.session.add_all([pending_offer, approved_offer])
        db.session.flush()
        pending = TaskSubmission(
            task_id=pending_offer.id,
            user_id=self.member_id,
            proof="Pending task completion evidence.",
            reward_amount=450,
            status="pending",
        )
        approved = TaskSubmission(
            task_id=approved_offer.id,
            user_id=self.admin_id,
            proof="Approved task completion evidence.",
            reward_amount=450,
            status="approved",
        )
        db.session.add_all([pending, approved])
        db.session.commit()

        upgrade_local_sqlite_task_pass_daily_rewards()
        db.session.expire_all()
        self.assertEqual(db.session.get(TaskOffer, pending_offer.id).reward_amount, 100)
        self.assertEqual(db.session.get(TaskSubmission, pending.id).reward_amount, 100)
        self.assertEqual(db.session.get(TaskSubmission, approved.id).reward_amount, 450)


if __name__ == "__main__":
    unittest.main()

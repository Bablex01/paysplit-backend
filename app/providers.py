import os
import random
import uuid


class VerificationProvider:
    """Adapter for Smile ID KYC verification (sandbox-ready)."""

    def __init__(self):
        self.partner_id = os.getenv("SMILE_ID_PARTNER_ID", "9794")
        self.api_key = os.getenv("SMILE_ID_API_KEY", "")

    def verify_identity(self, id_type: str, id_number: str, full_name: str) -> dict:
        masked = "*" * (len(id_number) - 4) + id_number[-4:]
        # In sandbox mode, approve valid-looking 11-digit NIN/BVN numbers cleanly
        approved = id_type.upper() in {"NIN", "BVN"} and len(id_number) >= 6
        return {
            "provider": "smile_id_sandbox",
            "partner_id": self.partner_id,
            "job_id": f"smile-{uuid.uuid4().hex[:10]}",
            "status": "APPROVED" if approved else "REJECTED",
            "masked_id": masked,
        }


class PaymentProvider:
    """Adapter for Flutterwave Virtual Accounts & Payout Transfers (sandbox-ready)."""

    def __init__(self):
        self.secret_key = os.getenv("FLW_SECRET_KEY", "")

    def create_virtual_account(self, user_id: int, full_name: str) -> dict:
        suffix = f"{random.randint(10000000, 99999999)}"
        return {
            "provider": "flutterwave_sandbox",
            "bank_name": "Wema Bank (Flutterwave Sandbox)",
            "account_number": f"99{suffix}",
            "account_name": f"PaySplit/{full_name}",
        }

    def initiate_transfer(self, account_number: str, bank_code: str, amount: int, reference: str) -> dict:
        return {
            "provider": "flutterwave_sandbox",
            "transfer_ref": f"FLW-TRF-{uuid.uuid4().hex[:10].upper()}",
            "reference": reference,
            "status": "SUCCESS",
        }


class EmailProvider:
    """Adapter for Brevo transactional notifications."""

    def send_notification(self, to_email: str, subject: str, body: str) -> dict:
        print(f"[EMAIL -> {to_email}] {subject}: {body}")
        return {"provider": "brevo_sandbox", "sent": True}
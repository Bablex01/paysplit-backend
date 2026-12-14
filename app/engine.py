from fastapi import HTTPException
from sqlalchemy.orm import Session
from app.models import Beneficiary, LedgerEntry, SplitRule, User, Wallet
from app.providers import EmailProvider, PaymentProvider

payment_provider = PaymentProvider()
email_provider = EmailProvider()


def process_salary_inflow(db: Session, user_id: int, amount: int, reference: str) -> dict:
    user = db.query(User).filter(User.id == user_id).first()
    if not user:
        raise HTTPException(status_code=404, detail="User not found")

    if not user.email_verified or user.kyc_status != "APPROVED":
        raise HTTPException(
            status_code=403,
            detail="User must verify email and pass KYC approval before salary splits can execute.",
        )

    # 1. Idempotency check: prevent duplicate webhook/inflow processing
    existing = db.query(LedgerEntry).filter(LedgerEntry.reference == reference).first()
    if existing:
        return {
            "status": "DUPLICATE_IGNORED",
            "message": f"Reference '{reference}' has already been processed.",
            "main_balance": user.main_balance,
        }

    # 2. Credit incoming salary to user's main collection balance
    user.main_balance += amount
    db.add(
        LedgerEntry(
            user_id=user.id,
            reference=reference,
            entry_type="SALARY_INFLOW",
            direction="CREDIT",
            amount=amount,
            destination_label="Salary Collection Account",
            status="SUCCESS",
            note="Incoming salary credited",
        )
    )

    # 3. Fetch active split rules ordered by priority (1 = highest), then creation order
    rules = (
        db.query(SplitRule)
        .filter(SplitRule.user_id == user.id, SplitRule.is_active.is_(True))
        .order_by(SplitRule.priority.asc(), SplitRule.id.asc())
        .all()
    )

    remaining = amount
    total_allocated = 0
    breakdown = []

    for rule in rules:
        if rule.allocation_type == "FIXED":
            requested = rule.allocation_value
        elif rule.allocation_type == "PERCENTAGE":
            requested = (amount * rule.allocation_value) // 100
        else:
            continue

        item_ref = f"{reference}-RULE-{rule.id}"

        # Resolve destination
        if rule.destination_type == "WALLET":
            wallet = db.query(Wallet).filter(Wallet.id == rule.destination_id, Wallet.user_id == user.id).first()
            dest_label = f"Wallet: {wallet.name}" if wallet else f"Wallet #{rule.destination_id}"
        else:
            ben = db.query(Beneficiary).filter(Beneficiary.id == rule.destination_id, Beneficiary.user_id == user.id).first()
            dest_label = f"Beneficiary: {ben.name} ({ben.bank_name})" if ben else f"Beneficiary #{rule.destination_id}"

        # 4. Insufficient funds rule: skip this rule and keep checking lower-priority rules
        if remaining < requested:
            db.add(
                LedgerEntry(
                    user_id=user.id,
                    reference=item_ref,
                    entry_type="SKIPPED",
                    direction="NONE",
                    amount=requested,
                    destination_label=dest_label,
                    status="SKIPPED_INSUFFICIENT_FUNDS",
                    note=f"Needed {requested}, available {remaining}",
                )
            )
            breakdown.append(
                {
                    "rule_id": rule.id,
                    "rule_name": rule.name,
                    "destination": dest_label,
                    "requested": requested,
                    "allocated": 0,
                    "status": "SKIPPED_INSUFFICIENT_FUNDS",
                }
            )
            continue

        # 5. Execute allocation (Wallet internal credit OR Beneficiary external transfer)
        user.main_balance -= requested
        remaining -= requested
        total_allocated += requested

        if rule.destination_type == "WALLET" and wallet:
            wallet.balance += requested
            entry_type = "WALLET_ALLOCATION"
            note = f"Allocated to {wallet.name}"
        elif rule.destination_type == "BENEFICIARY" and ben:
            tx = payment_provider.initiate_transfer(ben.account_number, ben.bank_code, requested, item_ref)
            entry_type = "BENEFICIARY_TRANSFER"
            note = f"Transfer ref: {tx['transfer_ref']}"
        else:
            continue

        db.add(
            LedgerEntry(
                user_id=user.id,
                reference=item_ref,
                entry_type=entry_type,
                direction="DEBIT",
                amount=requested,
                destination_label=dest_label,
                status="SUCCESS",
                note=note,
            )
        )
        breakdown.append(
            {
                "rule_id": rule.id,
                "rule_name": rule.name,
                "destination": dest_label,
                "requested": requested,
                "allocated": requested,
                "status": "SUCCESS",
            }
        )

    db.commit()
    db.refresh(user)

    email_provider.send_notification(
        user.email,
        "PaySplit Salary Execution Complete",
        f"Salary {amount} processed: {total_allocated} split across {len(breakdown)} rule(s), {remaining} remaining.",
    )

    return {
        "status": "COMPLETED",
        "reference": reference,
        "salary_received": amount,
        "total_allocated": total_allocated,
        "remaining_in_main_balance": user.main_balance,
        "breakdown": breakdown,
    }
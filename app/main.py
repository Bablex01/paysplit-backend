import csv
import io
from fastapi import Depends, FastAPI, HTTPException
from fastapi.responses import StreamingResponse
from sqlalchemy.orm import Session
from app.database import Base, engine, get_db
from app.engine import process_salary_inflow
from app.models import (
    Beneficiary,
    CreateBeneficiaryRequest,
    CreateSplitRuleRequest,
    CreateWalletRequest,
    LedgerEntry,
    RegisterRequest,
    SalaryInflowRequest,
    SplitRule,
    User,
    VerifyKycRequest,
    Wallet,
)
from app.providers import EmailProvider, PaymentProvider, VerificationProvider

Base.metadata.create_all(bind=engine)

app = FastAPI(
    title="PaySplit Backend API",
    description="Automated salary routing, KYC verification, double-entry ledger, and split engine.",
    version="1.0.0",
)

verification_provider = VerificationProvider()
payment_provider = PaymentProvider()
email_provider = EmailProvider()


@app.get("/health", tags=["System"])
def health_check():
    return {"status": "ok", "service": "PaySplit API"}


@app.post("/auth/register", tags=["Auth & KYC"])
def register_user(payload: RegisterRequest, db: Session = Depends(get_db)):
    if db.query(User).filter(User.email == payload.email).first():
        raise HTTPException(status_code=400, detail="Email already registered")

    user = User(
        full_name=payload.full_name,
        email=payload.email,
        password=payload.password,
        email_verified=True,  # Auto-verified in sandbox for seamless API testing
    )
    db.add(user)
    db.commit()
    db.refresh(user)

    email_provider.send_notification(user.email, "Welcome to PaySplit", "Your account has been created.")
    return {
        "id": user.id,
        "full_name": user.full_name,
        "email": user.email,
        "email_verified": user.email_verified,
        "kyc_status": user.kyc_status,
    }


@app.post("/kyc/verify", tags=["Auth & KYC"])
def verify_kyc(payload: VerifyKycRequest, db: Session = Depends(get_db)):
    user = db.query(User).filter(User.id == payload.user_id).first()
    if not user:
        raise HTTPException(status_code=404, detail="User not found")

    result = verification_provider.verify_identity(payload.id_type, payload.id_number, user.full_name)
    user.kyc_status = result["status"]
    user.kyc_id_type = payload.id_type.upper()
    user.kyc_masked_id = result["masked_id"]

    # Provision virtual account immediately upon KYC approval
    if user.kyc_status == "APPROVED" and not user.virtual_account_number:
        va = payment_provider.create_virtual_account(user.id, user.full_name)
        user.virtual_account_number = va["account_number"]
        user.virtual_bank_name = va["bank_name"]

    db.commit()
    db.refresh(user)

    return {
        "user_id": user.id,
        "kyc_status": user.kyc_status,
        "masked_id": user.kyc_masked_id,
        "virtual_account": {
            "bank_name": user.virtual_bank_name,
            "account_number": user.virtual_account_number,
        },
    }


@app.get("/users/{user_id}/dashboard", tags=["Users"])
def get_user_dashboard(user_id: int, db: Session = Depends(get_db)):
    user = db.query(User).filter(User.id == user_id).first()
    if not user:
        raise HTTPException(status_code=404, detail="User not found")
    return {
        "id": user.id,
        "full_name": user.full_name,
        "kyc_status": user.kyc_status,
        "virtual_account_number": user.virtual_account_number,
        "virtual_bank_name": user.virtual_bank_name,
        "main_balance": user.main_balance,
        "wallets": [{"id": w.id, "name": w.name, "balance": w.balance, "target": w.target_amount} for w in user.wallets],
        "beneficiaries": [{"id": b.id, "name": b.name, "bank": b.bank_name, "account": b.account_number} for b in user.beneficiaries],
    }


@app.post("/wallets", tags=["Wallets & Beneficiaries"])
def create_wallet(payload: CreateWalletRequest, db: Session = Depends(get_db)):
    user = db.query(User).filter(User.id == payload.user_id).first()
    if not user:
        raise HTTPException(status_code=404, detail="User not found")

    wallet = Wallet(
        user_id=payload.user_id,
        name=payload.name,
        category=payload.category,
        target_amount=payload.target_amount,
    )
    db.add(wallet)
    db.commit()
    db.refresh(wallet)
    return wallet


@app.post("/beneficiaries", tags=["Wallets & Beneficiaries"])
def create_beneficiary(payload: CreateBeneficiaryRequest, db: Session = Depends(get_db)):
    user = db.query(User).filter(User.id == payload.user_id).first()
    if not user:
        raise HTTPException(status_code=404, detail="User not found")

    ben = Beneficiary(
        user_id=payload.user_id,
        name=payload.name,
        bank_code=payload.bank_code,
        bank_name=payload.bank_name,
        account_number=payload.account_number,
    )
    db.add(ben)
    db.commit()
    db.refresh(ben)
    return ben


@app.post("/split-rules", tags=["Split Engine"])
def create_split_rule(payload: CreateSplitRuleRequest, db: Session = Depends(get_db)):
    dest_type = payload.destination_type.upper()
    alloc_type = payload.allocation_type.upper()

    if dest_type not in {"WALLET", "BENEFICIARY"}:
        raise HTTPException(status_code=400, detail="destination_type must be WALLET or BENEFICIARY")
    if alloc_type not in {"FIXED", "PERCENTAGE"}:
        raise HTTPException(status_code=400, detail="allocation_type must be FIXED or PERCENTAGE")
    if alloc_type == "PERCENTAGE" and payload.allocation_value > 100:
        raise HTTPException(status_code=400, detail="Percentage cannot exceed 100")

    existing = (
        db.query(SplitRule)
        .filter(
            SplitRule.user_id == payload.user_id,
            SplitRule.destination_type == dest_type,
            SplitRule.destination_id == payload.destination_id,
        )
        .first()
    )
    if existing:
        raise HTTPException(status_code=400, detail="A split rule already exists for this destination")

    rule = SplitRule(
        user_id=payload.user_id,
        name=payload.name,
        destination_type=dest_type,
        destination_id=payload.destination_id,
        allocation_type=alloc_type,
        allocation_value=payload.allocation_value,
        priority=payload.priority,
    )
    db.add(rule)
    db.commit()
    db.refresh(rule)
    return rule


@app.get("/split-rules/{user_id}", tags=["Split Engine"])
def list_split_rules(user_id: int, db: Session = Depends(get_db)):
    return (
        db.query(SplitRule)
        .filter(SplitRule.user_id == user_id)
        .order_by(SplitRule.priority.asc(), SplitRule.id.asc())
        .all()
    )


@app.post("/webhooks/salary-inflow", tags=["Split Engine"])
def trigger_salary_inflow(payload: SalaryInflowRequest, db: Session = Depends(get_db)):
    """Simulates a confirmed salary deposit into the user's virtual account and runs all active split rules."""
    return process_salary_inflow(db, payload.user_id, payload.amount, payload.reference)


@app.get("/ledger/{user_id}", tags=["Ledger & Statements"])
def get_user_ledger(user_id: int, db: Session = Depends(get_db)):
    entries = (
        db.query(LedgerEntry)
        .filter(LedgerEntry.user_id == user_id)
        .order_by(LedgerEntry.id.desc())
        .all()
    )
    return {"user_id": user_id, "count": len(entries), "entries": entries}


@app.get("/ledger/{user_id}/export.csv", tags=["Ledger & Statements"])
def export_ledger_csv(user_id: int, db: Session = Depends(get_db)):
    entries = db.query(LedgerEntry).filter(LedgerEntry.user_id == user_id).order_by(LedgerEntry.id.asc()).all()
    output = io.StringIO()
    writer = csv.writer(output)
    writer.writerow(["Reference", "Type", "Direction", "Amount", "Destination", "Status", "Note", "Created At"])
    for e in entries:
        writer.writerow([e.reference, e.entry_type, e.direction, e.amount, e.destination_label, e.status, e.note, e.created_at])
    output.seek(0)
    return StreamingResponse(
        iter([output.getvalue()]),
        media_type="text/csv",
        headers={"Content-Disposition": f"attachment; filename=paysplit_statement_user_{user_id}.csv"},
    )
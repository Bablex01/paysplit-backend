from datetime import datetime, timezone
from typing import Optional
from pydantic import BaseModel, Field
from sqlalchemy import Boolean, Column, DateTime, ForeignKey, Integer, String, UniqueConstraint
from sqlalchemy.orm import relationship
from app.database import Base


def utcnow():
    return datetime.now(timezone.utc)


# --- SQLAlchemy Database Models ---

class User(Base):
    __tablename__ = "users"

    id = Column(Integer, primary_key=True, index=True)
    full_name = Column(String, nullable=False)
    email = Column(String, unique=True, index=True, nullable=False)
    password = Column(String, nullable=False)
    email_verified = Column(Boolean, default=False)
    kyc_status = Column(String, default="NOT_STARTED")  # NOT_STARTED | APPROVED | REJECTED
    kyc_id_type = Column(String, nullable=True)
    kyc_masked_id = Column(String, nullable=True)
    virtual_account_number = Column(String, unique=True, nullable=True)
    virtual_bank_name = Column(String, nullable=True)
    main_balance = Column(Integer, default=0)  # Stored in whole Naira for clarity
    created_at = Column(DateTime, default=utcnow)

    wallets = relationship("Wallet", back_populates="user")
    beneficiaries = relationship("Beneficiary", back_populates="user")
    rules = relationship("SplitRule", back_populates="user")


class Wallet(Base):
    __tablename__ = "wallets"

    id = Column(Integer, primary_key=True, index=True)
    user_id = Column(Integer, ForeignKey("users.id"), nullable=False)
    name = Column(String, nullable=False)
    category = Column(String, default="Savings")
    target_amount = Column(Integer, nullable=True)
    balance = Column(Integer, default=0)
    created_at = Column(DateTime, default=utcnow)

    user = relationship("User", back_populates="wallets")


class Beneficiary(Base):
    __tablename__ = "beneficiaries"

    id = Column(Integer, primary_key=True, index=True)
    user_id = Column(Integer, ForeignKey("users.id"), nullable=False)
    name = Column(String, nullable=False)
    bank_code = Column(String, nullable=False)
    bank_name = Column(String, nullable=False)
    account_number = Column(String, nullable=False)
    created_at = Column(DateTime, default=utcnow)

    user = relationship("User", back_populates="beneficiaries")


class SplitRule(Base):
    __tablename__ = "split_rules"
    __table_args__ = (
        UniqueConstraint("user_id", "destination_type", "destination_id", name="uq_user_destination_rule"),
    )

    id = Column(Integer, primary_key=True, index=True)
    user_id = Column(Integer, ForeignKey("users.id"), nullable=False)
    name = Column(String, nullable=False)
    destination_type = Column(String, nullable=False)  # WALLET | BENEFICIARY
    destination_id = Column(Integer, nullable=False)
    allocation_type = Column(String, nullable=False)  # FIXED | PERCENTAGE
    allocation_value = Column(Integer, nullable=False)  # Naira amount or whole percentage (1..100)
    priority = Column(Integer, default=1)  # 1 = highest priority
    is_active = Column(Boolean, default=True)
    created_at = Column(DateTime, default=utcnow)

    user = relationship("User", back_populates="rules")


class LedgerEntry(Base):
    __tablename__ = "ledger_entries"

    id = Column(Integer, primary_key=True, index=True)
    user_id = Column(Integer, ForeignKey("users.id"), nullable=False)
    reference = Column(String, unique=True, index=True, nullable=False)
    entry_type = Column(String, nullable=False)  # SALARY_INFLOW | WALLET_ALLOCATION | BENEFICIARY_TRANSFER | SKIPPED
    direction = Column(String, nullable=False)  # CREDIT | DEBIT | NONE
    amount = Column(Integer, nullable=False)
    destination_label = Column(String, nullable=False)
    status = Column(String, nullable=False)  # SUCCESS | SKIPPED_INSUFFICIENT_FUNDS | FAILED
    note = Column(String, nullable=True)
    created_at = Column(DateTime, default=utcnow)


# --- Pydantic Request Schemas ---

class RegisterRequest(BaseModel):
    full_name: str = Field(..., example="Kudus Olapade")
    email: str = Field(..., example="kudus@paysplit.dev")
    password: str = Field(..., min_length=4, example="secret123")


class VerifyKycRequest(BaseModel):
    user_id: int = Field(..., example=1)
    id_type: str = Field(..., example="NIN", description="NIN or BVN")
    id_number: str = Field(..., min_length=6, example="12345678901")


class CreateWalletRequest(BaseModel):
    user_id: int = Field(..., example=1)
    name: str = Field(..., example="Emergency Savings")
    category: str = Field(default="Savings", example="Savings")
    target_amount: Optional[int] = Field(default=None, example=1000000)


class CreateBeneficiaryRequest(BaseModel):
    user_id: int = Field(..., example=1)
    name: str = Field(..., example="Mother")
    bank_code: str = Field(..., example="044")
    bank_name: str = Field(..., example="Access Bank")
    account_number: str = Field(..., min_length=10, max_length=10, example="0123456789")


class CreateSplitRuleRequest(BaseModel):
    user_id: int = Field(..., example=1)
    name: str = Field(..., example="10% Tax/Tithe Wallet")
    destination_type: str = Field(..., example="WALLET", description="WALLET or BENEFICIARY")
    destination_id: int = Field(..., example=1)
    allocation_type: str = Field(..., example="PERCENTAGE", description="FIXED or PERCENTAGE")
    allocation_value: int = Field(..., gt=0, example=10)
    priority: int = Field(default=1, ge=1, le=10, example=1)


class SalaryInflowRequest(BaseModel):
    user_id: int = Field(..., example=1)
    amount: int = Field(..., gt=0, example=600000)
    reference: str = Field(..., example="SAL-2026-12-001")
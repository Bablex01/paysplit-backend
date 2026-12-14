from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from app.database import Base, get_db
from app.main import app

SQLALCHEMY_DATABASE_URL = "sqlite:///./test_paysplit.db"
test_engine = create_engine(SQLALCHEMY_DATABASE_URL, connect_args={"check_same_thread": False})
TestingSessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=test_engine)


def override_get_db():
    db = TestingSessionLocal()
    try:
        yield db
    finally:
        db.close()


app.dependency_overrides[get_db] = override_get_db
client = TestClient(app)


def setup_function():
    Base.metadata.drop_all(bind=test_engine)
    Base.metadata.create_all(bind=test_engine)


def test_salary_split_and_idempotency():
    # 1. Register user and approve KYC
    user_res = client.post(
        "/auth/register",
        json={"full_name": "Kudus Olapade", "email": "kudus@example.com", "password": "password123"},
    )
    assert user_res.status_code == 200
    user_id = user_res.json()["id"]

    kyc_res = client.post(
        "/kyc/verify",
        json={"user_id": user_id, "id_type": "NIN", "id_number": "12345678901"},
    )
    assert kyc_res.status_code == 200
    assert kyc_res.json()["kyc_status"] == "APPROVED"

    # 2. Create wallets and beneficiaries
    wallet_res = client.post(
        "/wallets",
        json={"user_id": user_id, "name": "Savings", "category": "Savings", "target_amount": 1000000},
    )
    wallet_id = wallet_res.json()["id"]

    emergency_wallet_res = client.post(
        "/wallets",
        json={"user_id": user_id, "name": "Emergency Fund", "category": "Emergency", "target_amount": 500000},
    )
    emergency_wallet_id = emergency_wallet_res.json()["id"]

    mother_res = client.post(
        "/beneficiaries",
        json={"user_id": user_id, "name": "Mother", "bank_code": "044", "bank_name": "Access Bank", "account_number": "0123456789"},
    )
    mother_id = mother_res.json()["id"]

    brother_res = client.post(
        "/beneficiaries",
        json={"user_id": user_id, "name": "Brother", "bank_code": "058", "bank_name": "GTBank", "account_number": "0987654321"},
    )
    brother_id = brother_res.json()["id"]

    # 3. Create rules: 10% (60,000), 100,000 Mother, 50,000 Brother, 200,000 Savings -> total 410,000, remaining 190,000
    client.post(
        "/split-rules",
        json={"user_id": user_id, "name": "10% Rule", "destination_type": "WALLET", "destination_id": wallet_id, "allocation_type": "PERCENTAGE", "allocation_value": 10, "priority": 1},
    )
    client.post(
        "/split-rules",
        json={"user_id": user_id, "name": "Mother Allowance", "destination_type": "BENEFICIARY", "destination_id": mother_id, "allocation_type": "FIXED", "allocation_value": 100000, "priority": 2},
    )
    client.post(
        "/split-rules",
        json={"user_id": user_id, "name": "Brother Allowance", "destination_type": "BENEFICIARY", "destination_id": brother_id, "allocation_type": "FIXED", "allocation_value": 50000, "priority": 3},
    )
    client.post(
        "/split-rules",
        json={"user_id": user_id, "name": "Save 200k", "destination_type": "WALLET", "destination_id": emergency_wallet_id, "allocation_type": "FIXED", "allocation_value": 200000, "priority": 4},
    )

    # Note: second rule on same wallet_id should fail because max 1 rule per destination
    dup_dest = client.post(
        "/split-rules",
        json={"user_id": user_id, "name": "Extra Wallet Rule", "destination_type": "WALLET", "destination_id": wallet_id, "allocation_type": "FIXED", "allocation_value": 5000, "priority": 5},
    )
    assert dup_dest.status_code == 400

    # 4. Trigger 600,000 salary inflow
    inflow = client.post(
        "/webhooks/salary-inflow",
        json={"user_id": user_id, "amount": 600000, "reference": "PAY-DEC-2026-001"},
    )
    assert inflow.status_code == 200
    data = inflow.json()
    assert data["total_allocated"] == 410000
    assert data["remaining_in_main_balance"] == 190000

    # 5. Re-sending the same reference should be ignored idempotently
    duplicate = client.post(
        "/webhooks/salary-inflow",
        json={"user_id": user_id, "amount": 600000, "reference": "PAY-DEC-2026-001"},
    )
    assert duplicate.status_code == 200
    assert duplicate.json()["status"] == "DUPLICATE_IGNORED"
    assert duplicate.json()["main_balance"] == 190000
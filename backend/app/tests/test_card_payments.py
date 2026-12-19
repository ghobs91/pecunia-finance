"""Card payments are not spending; only the card's own purchases are.

Reported bug: "credit card bill payments shouldn't be factored under spending,
the actual transactions from those credit cards are what should be factored".
The payments dominated the spending breakdown ("Bill Payments 54%") and hid the
categories the money was actually spent in. Follow-up: the payments must not be
counted "at all", even when the card they paid has no imported purchases — a
payment is a transfer between the household's own accounts in every case.

What a missing card statement costs is reported instead of hidden: the amounts
are named in the analytics caveats and in the data-quality issues.
"""

from datetime import date
from decimal import Decimal

from app.models.accounts import FinancialAccount, Institution
from app.models.entities import Household
from app.models.transactions import Category, Transaction
from app.services.card_payments import (
    TRANSFER_CATEGORY,
    card_coverage_note,
    looks_like_card_payment,
    resolve_card_account,
    uncovered_card_payments,
)
from app.services.recognition import recognize_household


def _household(db) -> Household:
    hh = Household(name="Card Test", currency="USD")
    db.add(hh)
    db.flush()
    return hh


def _institution(db, hh, name) -> Institution:
    institution = Institution(household_id=hh.id, name=name)
    db.add(institution)
    db.flush()
    return institution


def _account(db, hh, name, type_, institution=None) -> FinancialAccount:
    account = FinancialAccount(
        household_id=hh.id,
        name=name,
        type=type_,
        institution_id=institution.id if institution else None,
    )
    db.add(account)
    db.flush()
    return account


def _category(db, hh, name, kind="expense") -> Category:
    category = Category(household_id=hh.id, name=name, kind=kind)
    db.add(category)
    db.flush()
    return category


def _txn(
    db,
    hh,
    account,
    day: date,
    amount,
    *,
    payee: str | None = None,
    description: str | None = None,
    category: Category | None = None,
    category_source: str = "none",
    transfer: bool = False,
) -> Transaction:
    txn = Transaction(
        household_id=hh.id,
        account_id=account.id,
        posted_date=day,
        amount=Decimal(str(amount)),
        payee=payee,
        original_description=description,
        category_id=category.id if category else None,
        category_source=category_source,
        is_transfer=transfer,
        status="posted",
    )
    db.add(txn)
    db.flush()
    return txn


def test_payment_to_a_card_in_the_ledger_is_not_spending(db):
    """The card's charges describe the money; the payment is just the transfer."""
    hh = _household(db)
    chase = _institution(db, hh, "Chase Bank")
    checking = _account(db, hh, "Spend", "checking")
    card = _account(db, hh, "Chase Sapphire Preferred", "credit_card", chase)

    _txn(db, hh, card, date(2026, 9, 5), -210.40, payee="WHOLE FOODS", description="WHOLE FOODS")
    payment = _txn(
        db,
        hh,
        checking,
        date(2026, 9, 18),
        -2306.82,
        description="CHASE CREDIT CRD EPAY ACH WEB xxxxxx6012",
    )

    summary = recognize_household(db, household_id=hh.id)

    assert summary["card_payments_flagged"] == 1
    assert summary["card_payments_without_rows"] == 0
    assert payment.is_transfer is True


def test_payment_with_no_card_rows_is_still_excluded_from_spending(db):
    """Chase history starts in August; the March payment's purchases are missing.

    The payment is not spending either way — it is a transfer — so it leaves the
    report, and the hole is reported as uncovered card spending.
    """
    hh = _household(db)
    chase = _institution(db, hh, "Chase Bank")
    checking = _account(db, hh, "Spend", "checking")
    _account(db, hh, "Chase Sapphire Preferred", "credit_card", chase)
    bills = _category(db, hh, "Bill Payments")
    transfer = _category(db, hh, TRANSFER_CATEGORY, kind="transfer")
    payment = _txn(
        db,
        hh,
        checking,
        date(2026, 3, 2),
        -15950.0,
        description="CHASE CREDIT CRD EPAY ACH WEB xxxxxx6012",
        category=bills,
        category_source="import",
    )

    summary = recognize_household(db, household_id=hh.id)

    assert summary["card_payments_flagged"] == 1
    assert summary["card_payments_without_rows"] == 1
    assert payment.is_transfer is True
    assert payment.category_id == transfer.id
    assert payment.category_source == "system"


def test_payment_to_an_unlinked_card_is_never_guessed_onto_another_card(db):
    """An Apple Card payment is not the Chase card's payment, whatever the gap."""
    hh = _household(db)
    chase = _institution(db, hh, "Chase Bank")
    checking = _account(db, hh, "Spend", "checking")
    card = _account(db, hh, "Chase Sapphire Preferred", "credit_card", chase)
    _txn(db, hh, card, date(2026, 11, 3), -88.10, payee="TRADER JOE'S", description="TRADER JOE'S")

    apple = _txn(
        db, hh, checking, date(2026, 11, 18), -736.01, description="APPLECARD GSBANK PAYMENT ACH"
    )

    summary = recognize_household(db, household_id=hh.id)

    assert apple.is_transfer is True
    assert summary["card_payments_without_rows"] == 1
    # The uncovered amount is attributed to the Apple Card's own label, not Chase.
    uncovered = uncovered_card_payments(
        db, household_id=hh.id, start=date(2026, 11, 1), end=date(2026, 11, 30)
    )
    assert [group["label"] for group in uncovered["groups"]] == ["Apple Card"]
    assert uncovered["groups"][0]["linked"] is False
    assert uncovered["total"] == 736.01


def test_user_category_is_kept_but_the_row_still_leaves_spending(db):
    hh = _household(db)
    checking = _account(db, hh, "Spend", "checking")
    mine = _category(db, hh, "Card Bills")
    payment = _txn(
        db,
        hh,
        checking,
        date(2026, 3, 2),
        -500.0,
        description="CHASE CREDIT CRD EPAY",
        category=mine,
        category_source="user",
    )

    recognize_household(db, household_id=hh.id)

    assert payment.category_id == mine.id
    assert payment.category_source == "user"
    assert payment.is_transfer is True


def test_recognition_is_idempotent_for_card_payments(db):
    hh = _household(db)
    chase = _institution(db, hh, "Chase Bank")
    checking = _account(db, hh, "Spend", "checking")
    card = _account(db, hh, "Chase Sapphire Preferred", "credit_card", chase)
    _txn(db, hh, card, date(2026, 9, 5), -210.40, payee="WHOLE FOODS")
    _txn(db, hh, checking, date(2026, 9, 18), -210.40, description="CHASE CREDIT CRD EPAY")
    _txn(db, hh, checking, date(2026, 3, 2), -500.0, description="APPLECARD GSBANK PAYMENT ACH")

    first = recognize_household(db, household_id=hh.id)
    second = recognize_household(db, household_id=hh.id)

    assert first["card_payments_flagged"] == 2
    assert first["card_payments_without_rows"] == 1
    assert second["card_payments_flagged"] == 0
    assert second["card_payments_without_rows"] == 0


def test_no_payment_survives_in_the_spending_flows(db):
    from app.analytics.spending import spending_category_merchant_flows

    hh = _household(db)
    chase = _institution(db, hh, "Chase Bank")
    checking = _account(db, hh, "Spend", "checking")
    card = _account(db, hh, "Chase Sapphire Preferred", "credit_card", chase)
    groceries = _category(db, hh, "Groceries")
    _txn(
        db,
        hh,
        card,
        date(2026, 9, 5),
        -210.40,
        payee="WHOLE FOODS",
        description="WHOLE FOODS",
        category=groceries,
        category_source="user",
    )
    _txn(db, hh, checking, date(2026, 9, 18), -210.40, description="CHASE CREDIT CRD EPAY")
    _txn(db, hh, checking, date(2026, 9, 20), -736.01, description="APPLECARD GSBANK PAYMENT ACH")

    recognize_household(db, household_id=hh.id)
    result = spending_category_merchant_flows(
        db, hh.id, start_date=date(2026, 9, 1), end_date=date(2026, 9, 30)
    )

    flows = result["metrics"]["flows"]
    assert [flow["category_name"] for flow in flows] == ["Groceries"]
    assert Decimal(str(result["metrics"]["total_spending"])) == Decimal("210.40")
    # ... and the payment with no purchases behind it is named, not silent.
    assert any("736.01" in caveat for caveat in result["caveats"])


def test_payments_leave_spending_and_the_gap_is_stated(db):
    from app.analytics.income_allocation import calculate_income_allocation

    hh = _household(db)
    checking = _account(db, hh, "Spend", "checking")
    salary = _category(db, hh, "Salary", kind="income")
    _txn(
        db,
        hh,
        checking,
        date(2026, 3, 1),
        5000,
        description="PAYROLL ACH CREDIT",
        category=salary,
        category_source="system",
    )
    _txn(db, hh, checking, date(2026, 3, 2), -900, description="APPLECARD GSBANK PAYMENT ACH")

    recognize_household(db, household_id=hh.id)
    result = calculate_income_allocation(
        db, hh.id, start_date=date(2026, 3, 1), end_date=date(2026, 3, 31)
    )
    month = next(m for m in result["metrics"]["months"] if m["period"] == "2026-03")

    # The payment is not spending at all...
    assert Decimal(str(month["spending_total"])) == Decimal("0.00")
    assert month["spending_categories"] == []
    # ...and the money it hides is called out.
    caveat = next(c for c in month["caveats"] if "card payments is excluded" in c)
    assert "900.00" in caveat
    assert "not linked" in caveat


def test_covered_payments_produce_no_gap_caveat(db):
    from app.analytics.income_allocation import calculate_income_allocation

    hh = _household(db)
    chase = _institution(db, hh, "Chase Bank")
    checking = _account(db, hh, "Spend", "checking")
    card = _account(db, hh, "Chase Sapphire Preferred", "credit_card", chase)
    salary = _category(db, hh, "Salary", kind="income")
    groceries = _category(db, hh, "Groceries")
    _txn(
        db,
        hh,
        checking,
        date(2026, 9, 1),
        5000,
        description="PAYROLL ACH CREDIT",
        category=salary,
        category_source="system",
    )
    _txn(
        db,
        hh,
        card,
        date(2026, 9, 5),
        -210.40,
        payee="WHOLE FOODS",
        category=groceries,
        category_source="user",
    )
    _txn(db, hh, checking, date(2026, 9, 18), -210.40, description="CHASE CREDIT CRD EPAY")

    recognize_household(db, household_id=hh.id)
    result = calculate_income_allocation(
        db, hh.id, start_date=date(2026, 9, 1), end_date=date(2026, 9, 30)
    )
    month = next(m for m in result["metrics"]["months"] if m["period"] == "2026-09")

    assert Decimal(str(month["spending_total"])) == Decimal("210.40")
    assert not any("card payments is excluded" in c for c in month["caveats"])


def test_gap_groups_name_the_card_and_its_history_start(db):
    hh = _household(db)
    chase = _institution(db, hh, "Chase Bank")
    checking = _account(db, hh, "Spend", "checking")
    card = _account(db, hh, "Chase Sapphire Preferred", "credit_card", chase)
    _txn(db, hh, card, date(2026, 8, 27), -42.10, payee="WHOLE FOODS")
    _txn(db, hh, checking, date(2026, 3, 2), -500.0, description="CHASE CREDIT CRD EPAY")
    _txn(db, hh, checking, date(2026, 11, 18), -736.01, description="APPLECARD GSBANK PAYMENT ACH")
    # The same card, spelled the way the bank names it on the other rail.
    _txn(db, hh, checking, date(2026, 11, 20), -541.50, payee="Apple Credit Card")

    uncovered = uncovered_card_payments(
        db, household_id=hh.id, start=date(2026, 3, 1), end=date(2026, 11, 30)
    )

    assert uncovered["count"] == 3
    labels = {group["label"]: group for group in uncovered["groups"]}
    # Two spellings of the Apple Card are one card, not two.
    assert set(labels) == {"Chase Sapphire Preferred", "Apple Card"}
    assert labels["Chase Sapphire Preferred"]["linked"] is True
    assert labels["Chase Sapphire Preferred"]["history_start"] == "2026-08-27"
    assert labels["Apple Card"]["linked"] is False
    note = card_coverage_note(uncovered)
    assert "Chase Sapphire Preferred (transactions start 2026-08-27)" in note
    assert "Apple Card (not linked)" in note


def test_payment_markers_are_card_specific():
    assert looks_like_card_payment("chase credit crd epay ach web xxxxxx6012")
    assert looks_like_card_payment("applecard gsbank payment ach")
    assert looks_like_card_payment("target card srvc payment")
    # A utility e-payment is a bill, and stays one.
    assert not looks_like_card_payment("lipa directpay ach debit")
    assert not looks_like_card_payment("invoice cloud webpayment")


def test_card_resolution_prefers_the_longest_issuer_match(db):
    hh = _household(db)
    amex = _institution(db, hh, "American Express")
    citi = _institution(db, hh, "Citi")
    gold = _account(db, hh, "Amex Gold", "credit_card", amex)
    double_cash = _account(db, hh, "Citi Double Cash", "credit_card", citi)
    accounts = [gold, double_cash]
    tokens = {
        gold.id: {"amex", "gold", "american"},
        double_cash.id: {"citi", "double", "cash"},
    }

    assert resolve_card_account("amex epayment amex gold", accounts, tokens) is gold
    assert (
        resolve_card_account("citi card online payment double cash", accounts, tokens)
        is double_cash
    )
    assert resolve_card_account("applecard gsbank payment ach", accounts, tokens) is None

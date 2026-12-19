"""Seed/demo dataset.

Creates a complete demo household when the database has none. Fully
deterministic (seeded RNG) so tests and demos behave identically.
Idempotent: exits cleanly when any household exists.

Run: python -m app.seed
"""

from __future__ import annotations

import random
from datetime import date, timedelta
from decimal import Decimal

from dateutil.relativedelta import relativedelta
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.config import settings
from app.database import SessionLocal
from app.logging_conf import configure_logging, get_logger
from app.models.accounts import AccountBalanceSnapshot, FinancialAccount, Institution
from app.models.entities import Household, User
from app.models.imports import ImportBatch
from app.models.investments import (
    InvestmentHoldingSnapshot,
    InvestmentSecurity,
    InvestmentTransaction,
)
from app.models.planning import (
    AssetAllocationTarget,
    CashReservePolicy,
    FinancialGoal,
    FundLabel,
    HouseholdProfile,
)
from app.models.transactions import (
    CategorizationRule,
    Category,
    Merchant,
    RecurringTransactionRule,
    Transaction,
)
from app.security.passwords import hash_password

log = get_logger("pecunia.seed")

RNG = random.Random(20260815)  # deterministic


def _d(day: int, month_offset: int = 0) -> date:
    """Date in a month offset relative to today's month, day-clamped."""
    anchor = date.today().replace(day=1) + relativedelta(months=month_offset)
    import calendar

    return date(
        anchor.year, anchor.month, min(day, calendar.monthrange(anchor.year, anchor.month)[1])
    )


def seed(db: Session) -> bool:
    """Seed if empty. Returns True when data was created."""
    if db.scalar(select(func.count()).select_from(Household)) > 0:
        log.info("seed_skipped_existing_data")
        return False

    log.info("seed_starting")
    date.today()

    # ---- Household & users -------------------------------------------------
    household = Household(name="Demo Household", timezone=settings.tz, currency="USD")
    db.add(household)
    db.flush()

    owner = User(
        household_id=household.id,
        email=settings.demo_user_email,
        display_name="Demo Owner",
        password_hash=hash_password(settings.demo_user_password),
        role="owner",
    )
    db.add(owner)
    db.flush()

    # ---- Institutions --------------------------------------------------------
    bank = Institution(household_id=household.id, name="Demo Community Bank", connector_type="csv")
    broker = Institution(
        household_id=household.id, name="Demo Brokerage", connector_type="broker_csv"
    )
    db.add_all([bank, broker])
    db.flush()

    # ---- Accounts ------------------------------------------------------------
    checking = FinancialAccount(
        household_id=household.id,
        institution_id=bank.id,
        name="Primary Checking",
        type="checking",
        account_number_last4="4821",
    )
    savings = FinancialAccount(
        household_id=household.id,
        institution_id=bank.id,
        name="High-Yield Savings",
        type="savings",
        account_number_last4="7319",
    )
    credit = FinancialAccount(
        household_id=household.id,
        institution_id=bank.id,
        name="Rewards Credit Card",
        type="credit_card",
        account_number_last4="9102",
    )
    brokerage = FinancialAccount(
        household_id=household.id,
        institution_id=broker.id,
        name="Taxable Brokerage",
        type="brokerage",
        account_number_last4="5534",
    )
    db.add_all([checking, savings, credit, brokerage])
    db.flush()

    # ---- Categories -----------------------------------------------------------
    def cat(
        name: str, kind: str = "expense", essential: bool = False, color: str | None = None
    ) -> Category:
        c = Category(
            household_id=household.id, name=name, kind=kind, is_essential=essential, color=color
        )
        db.add(c)
        db.flush()
        return c

    c_salary = cat("Salary", "income", color="#16a34a")
    c_mortgage = cat("Mortgage", "transfer", color="#0d9488")
    c_groceries = cat("Groceries", essential=True, color="#059669")
    c_utilities = cat("Utilities", essential=True, color="#d97706")
    c_internet = cat("Internet & Phone", essential=True, color="#7c3aed")
    c_insurance = cat("Insurance", essential=True, color="#0891b2")
    c_transport = cat("Transportation", essential=True, color="#64748b")
    c_health = cat("Healthcare", essential=True, color="#dc2626")
    c_dining = cat("Dining Out", color="#f59e0b")
    cat("Entertainment", color="#ec4899")
    c_shopping = cat("Shopping", color="#f97316")
    c_subscriptions = cat("Subscriptions", color="#8b5cf6")
    c_travel = cat("Travel", color="#0ea5e9")
    c_fitness = cat("Fitness", color="#10b981")
    c_care = cat("Personal Care", color="#c026d3")
    c_home = cat("Home Goods", color="#0f766e")
    cat("Childcare", essential=True, color="#db2777")
    cat("Taxes", essential=True, color="#b91c1c")
    cat("Loan Payments", essential=True, color="#4b5563")
    cat("Education", color="#4f46e5")
    c_transfer = cat("Internal Transfer", "transfer", color="#94a3b8")
    c_interest = cat("Interest & Dividends", "income", color="#22c55e")
    db.commit()

    # ---- Merchants -------------------------------------------------------------
    def merchant(name: str, default_cat: Category | None = None) -> Merchant:
        m = Merchant(
            household_id=household.id,
            name=name,
            normalized_name=name.lower().replace(" ", ""),
            default_category_id=default_cat.id if default_cat else None,
        )
        db.add(m)
        db.flush()
        return m

    m_safeway = merchant("Safeway", c_groceries)
    m_traderjoes = merchant("Trader Joe's", c_groceries)
    m_wholefoods = merchant("Whole Foods", c_groceries)
    m_costco = merchant("Costco", c_groceries)
    m_pge = merchant("Pacific Power & Gas", c_utilities)
    m_water = merchant("City Water Utility", c_utilities)
    m_comcast = merchant("Comcast Internet", c_internet)
    m_verizon = merchant("Verizon Wireless", c_internet)
    m_geico = merchant("Geico Auto", c_insurance)
    m_shell = merchant("Shell", c_transport)
    m_chevron = merchant("Chevron", c_transport)
    m_cvs = merchant("CVS Pharmacy", c_health)
    m_chipotle = merchant("Chipotle", c_dining)
    m_localbistro = merchant("Local Bistro", c_dining)
    m_starbucks = merchant("Starbucks", c_dining)
    m_amazon = merchant("Amazon", c_shopping)
    m_target = merchant("Target", c_shopping)
    m_netflix = merchant("Netflix", c_subscriptions)
    m_spotify = merchant("Spotify", c_subscriptions)
    m_apple = merchant("Apple Services", c_subscriptions)
    m_gym = merchant("City Fitness", c_fitness)
    m_barber = merchant("Great Clips", c_care)
    m_salon = merchant("Bella Nails & Spa", c_care)
    m_homedepot = merchant("Home Depot", c_home)
    m_airline = merchant("Demo Airlines", c_travel)
    m_hotel = merchant("Demo Hotels", c_travel)
    m_employer = merchant("Acme Corp Payroll", c_salary)
    m_broker = merchant("Demo Brokerage", c_transfer)
    db.commit()

    # ---- Categorization rules ---------------------------------------------------
    rules = [
        ("netflix", c_subscriptions),
        ("spotify", c_subscriptions),
        ("apple.com/bill", c_subscriptions),
        ("safeway", c_groceries),
        ("trader joe", c_groceries),
        ("whole foods", c_groceries),
        ("starbucks", c_dining),
        ("shell", c_transport),
        ("chevron", c_transport),
        ("great clips", c_care),
        ("bella nails", c_care),
        ("home depot", c_home),
    ]
    for i, (pattern, category) in enumerate(rules):
        db.add(
            CategorizationRule(
                household_id=household.id,
                description_pattern=pattern,
                category_id=category.id,
                priority=100 + i,
            )
        )
    db.commit()

    # ---- Seed batch ---------------------------------------------------------------
    batch = ImportBatch(
        household_id=household.id,
        source_type="seed",
        file_name="seed/demo-household",
        status="completed",
    )
    db.add(batch)
    db.flush()

    # ---- Transaction generation ---------------------------------------------------
    def add_txn(
        account: FinancialAccount,
        day: int,
        month_offset: int,
        amount: Decimal,
        merchant: Merchant | None,
        description: str,
        category: Category,
        *,
        is_transfer: bool = False,
        recurring_rule_id=None,
        external_id: str | None = None,
    ) -> Transaction | None:
        posted = _d(day, month_offset)
        # Current-month rows are only generated up to yesterday (no future data).
        if month_offset == 0 and posted > date.today() - timedelta(days=1):
            return None
        t = Transaction(
            household_id=household.id,
            account_id=account.id,
            posted_date=posted,
            amount=amount,
            currency="USD",
            merchant_id=merchant.id if merchant else None,
            payee=merchant.name if merchant else description,
            original_description=description,
            normalized_description=description.lower(),
            category_id=category.id,
            category_source="seed",
            is_transfer=is_transfer,
            status="posted",
            is_recurring=recurring_rule_id is not None,
            recurring_rule_id=recurring_rule_id,
            source_transaction_id=external_id,
            import_batch_id=batch.id,
        )
        db.add(t)
        return t

    def recurring_rule(
        name: str,
        merchant: Merchant,
        category: Category,
        account: FinancialAccount,
        amount: Decimal,
        frequency: str,
        day_of_month: int,
    ) -> RecurringTransactionRule:
        r = RecurringTransactionRule(
            household_id=household.id,
            account_id=account.id,
            merchant_id=merchant.id,
            category_id=category.id,
            description_pattern=name,
            expected_amount=amount,
            frequency=frequency,
            day_of_month=day_of_month,
            confidence=0.95,
            source="seed",
        )
        db.add(r)
        db.flush()
        return r

    r_internet = recurring_rule(
        "Internet", m_comcast, c_internet, checking, Decimal("-79.99"), "monthly", 5
    )
    r_phone = recurring_rule(
        "Phone", m_verizon, c_internet, checking, Decimal("-89.00"), "monthly", 12
    )
    r_insurance = recurring_rule(
        "Auto insurance", m_geico, c_insurance, checking, Decimal("-184.50"), "monthly", 15
    )
    r_netflix = recurring_rule(
        "Netflix", m_netflix, c_subscriptions, credit, Decimal("-15.49"), "monthly", 8
    )
    r_spotify = recurring_rule(
        "Spotify", m_spotify, c_subscriptions, credit, Decimal("-11.99"), "monthly", 3
    )
    r_icloud = recurring_rule(
        "iCloud", m_apple, c_subscriptions, credit, Decimal("-2.99"), "monthly", 20
    )
    r_gym = recurring_rule("Gym", m_gym, c_fitness, credit, Decimal("-49.00"), "monthly", 10)
    r_salary = recurring_rule(
        "Salary", m_employer, c_salary, checking, Decimal("2600.00"), "biweekly", 1
    )

    # 14 months of history ending yesterday.
    months = 14
    running_ext = 1000
    for offset in range(-months, 1):
        month = _d(1, offset)
        # Income: biweekly salary on 1st and 15th.
        for payday in (1, 15):
            running_ext += 1
            add_txn(
                checking,
                payday,
                offset,
                Decimal("2600.00"),
                m_employer,
                f"ACME CORP PAYROLL {month:%b} {payday}",
                c_salary,
                recurring_rule_id=r_salary.id,
                external_id=f"seed-sal-{running_ext}",
            )

        # Bills.
        running_ext += 1
        add_txn(
            checking,
            5,
            offset,
            Decimal("-79.99"),
            m_comcast,
            "COMCAST INTERNET PAYMENT",
            c_internet,
            recurring_rule_id=r_internet.id,
            external_id=f"seed-net-{running_ext}",
        )
        running_ext += 1
        add_txn(
            checking,
            12,
            offset,
            Decimal("-89.00"),
            m_verizon,
            "VERIZON WIRELESS AUTOPAY",
            c_internet,
            recurring_rule_id=r_phone.id,
            external_id=f"seed-phone-{running_ext}",
        )
        running_ext += 1
        add_txn(
            checking,
            15,
            offset,
            Decimal("-184.50"),
            m_geico,
            "GEICO AUTO INSURANCE",
            c_insurance,
            recurring_rule_id=r_insurance.id,
            external_id=f"seed-ins-{running_ext}",
        )
        running_ext += 1
        add_txn(
            checking,
            14,
            offset,
            Decimal(f"-{RNG.uniform(110, 190):.2f}"),
            m_pge,
            "PACIFIC POWER & GAS",
            c_utilities,
            external_id=f"seed-util-{running_ext}",
        )
        running_ext += 1
        add_txn(
            checking,
            18,
            offset,
            Decimal(f"-{RNG.uniform(45, 70):.2f}"),
            m_water,
            "CITY WATER UTILITY",
            c_utilities,
            external_id=f"seed-water-{running_ext}",
        )

        # Weekly groceries (Safeway/TJ/Whole Foods rotation).
        for week in range(4):
            running_ext += 1
            store = [m_safeway, m_traderjoes, m_wholefoods][(week + offset) % 3]
            add_txn(
                credit,
                3 + week * 7,
                offset,
                Decimal(f"-{RNG.uniform(70, 160):.2f}"),
                store,
                f"{store.name.upper()} GROCERY #{running_ext}",
                c_groceries,
                external_id=f"seed-groc-{running_ext}",
            )
        running_ext += 1
        add_txn(
            credit,
            22,
            offset,
            Decimal(f"-{RNG.uniform(140, 260):.2f}"),
            m_costco,
            "COSTCO WHSE",
            c_groceries,
            external_id=f"seed-costco-{running_ext}",
        )

        # Subscriptions on the credit card.
        for m, day, amount, rid in [
            (m_netflix, 8, Decimal("-15.49"), r_netflix),
            (m_spotify, 3, Decimal("-11.99"), r_spotify),
            (m_apple, 20, Decimal("-2.99"), r_icloud),
            (m_gym, 10, Decimal("-49.00"), r_gym),
        ]:
            running_ext += 1
            add_txn(
                credit,
                day,
                offset,
                amount,
                m,
                f"{m.name.upper()} SUBSCRIPTION",
                c_subscriptions if m is not m_gym else c_fitness,
                recurring_rule_id=rid.id,
                external_id=f"seed-sub-{running_ext}",
            )

        # Dining out 2-4 times.
        for _n in range(RNG.randint(2, 4)):
            running_ext += 1
            place = RNG.choice([m_chipotle, m_localbistro, m_starbucks, m_starbucks])
            add_txn(
                credit,
                RNG.randint(2, 27),
                offset,
                Decimal(f"-{RNG.uniform(9, 65):.2f}"),
                place,
                f"{place.name.upper()} POS {running_ext}",
                c_dining,
                external_id=f"seed-dine-{running_ext}",
            )

        # Transport: gas twice a month.
        for _n in range(2):
            running_ext += 1
            gas = RNG.choice([m_shell, m_chevron])
            add_txn(
                credit,
                6 + _n * 11,
                offset,
                Decimal(f"-{RNG.uniform(38, 62):.2f}"),
                gas,
                f"{gas.name.upper()} FUEL",
                c_transport,
                external_id=f"seed-gas-{running_ext}",
            )

        # Health / pharmacy occasionally.
        if RNG.random() < 0.5:
            running_ext += 1
            add_txn(
                credit,
                RNG.randint(4, 26),
                offset,
                Decimal(f"-{RNG.uniform(12, 55):.2f}"),
                m_cvs,
                "CVS PHARMACY",
                c_health,
                external_id=f"seed-cvs-{running_ext}",
            )

        # Personal care: a haircut roughly every six weeks, nails most months.
        if offset % 2 == 0:
            running_ext += 1
            add_txn(
                credit,
                12,
                offset,
                Decimal(f"-{RNG.uniform(28, 40):.2f}"),
                m_barber,
                "GREAT CLIPS #118",
                c_care,
                external_id=f"seed-hair-{running_ext}",
            )
        if RNG.random() < 0.7:
            running_ext += 1
            add_txn(
                credit,
                RNG.randint(5, 24),
                offset,
                Decimal(f"-{RNG.uniform(55, 95):.2f}"),
                m_salon,
                "BELLA NAILS AND SPA",
                c_care,
                external_id=f"seed-nails-{running_ext}",
            )

        # Home goods: hardware/housewares every other month or so.
        if RNG.random() < 0.5:
            running_ext += 1
            add_txn(
                credit,
                RNG.randint(3, 27),
                offset,
                Decimal(f"-{RNG.uniform(20, 120):.2f}"),
                m_homedepot,
                "HOME DEPOT #4521",
                c_home,
                external_id=f"seed-home-{running_ext}",
            )

        # Shopping: Amazon 1-2x, Target occasionally.
        for _n in range(RNG.randint(1, 2)):
            running_ext += 1
            add_txn(
                credit,
                RNG.randint(2, 26),
                offset,
                Decimal(f"-{RNG.uniform(18, 120):.2f}"),
                m_amazon,
                f"AMZN MKTP US {running_ext}",
                c_shopping,
                external_id=f"seed-amzn-{running_ext}",
            )
        if RNG.random() < 0.6:
            running_ext += 1
            add_txn(
                credit,
                RNG.randint(3, 25),
                offset,
                Decimal(f"-{RNG.uniform(25, 150):.2f}"),
                m_target,
                "TARGET STORE",
                c_shopping,
                external_id=f"seed-tgt-{running_ext}",
            )

        # Entertainment / travel: one trip in spring and one in fall.
        if offset in (-12, -5):
            running_ext += 1
            add_txn(
                credit,
                15,
                offset,
                Decimal(f"-{RNG.uniform(380, 520):.2f}"),
                m_airline,
                "DEMO AIRLINES TICKET",
                c_travel,
                external_id=f"seed-air-{running_ext}",
            )
            running_ext += 1
            add_txn(
                credit,
                19,
                offset,
                Decimal(f"-{RNG.uniform(420, 610):.2f}"),
                m_hotel,
                "DEMO HOTELS RESERVATION",
                c_travel,
                external_id=f"seed-hotel-{running_ext}",
            )

        # Credit card payment (transfer): checking -> credit card.
        cc_spend = RNG.uniform(1100, 1500)
        running_ext += 1
        add_txn(
            checking,
            24,
            offset,
            Decimal(f"-{cc_spend:.2f}"),
            m_broker,
            "CREDIT CARD PAYMENT (INTERNAL)",
            c_transfer,
            is_transfer=True,
            external_id=f"seed-ccpay-{running_ext}",
        )
        running_ext += 1
        add_txn(
            credit,
            24,
            offset,
            Decimal(f"{cc_spend:.2f}"),
            m_broker,
            "PAYMENT RECEIVED FROM CHECKING",
            c_transfer,
            is_transfer=True,
            external_id=f"seed-ccpay-{running_ext}",
        )

        # Savings transfer (transfer): checking -> savings.
        running_ext += 1
        add_txn(
            checking,
            26,
            offset,
            Decimal("-800.00"),
            m_broker,
            "TRANSFER TO SAVINGS (INTERNAL)",
            c_transfer,
            is_transfer=True,
            external_id=f"seed-sav-{running_ext}",
        )
        running_ext += 1
        add_txn(
            savings,
            26,
            offset,
            Decimal("800.00"),
            m_broker,
            "TRANSFER FROM CHECKING",
            c_transfer,
            is_transfer=True,
            external_id=f"seed-sav-{running_ext}",
        )

        # Brokerage contribution (transfer): checking -> brokerage.
        running_ext += 1
        add_txn(
            checking,
            25,
            offset,
            Decimal("-1200.00"),
            m_broker,
            "TRANSFER TO BROKERAGE (INTERNAL)",
            c_transfer,
            is_transfer=True,
            external_id=f"seed-brk-{running_ext}",
        )
        running_ext += 1
        add_txn(
            brokerage,
            25,
            offset,
            Decimal("1200.00"),
            m_broker,
            "TRANSFER FROM CHECKING",
            c_transfer,
            is_transfer=True,
            external_id=f"seed-brk-{running_ext}",
        )

        # Savings interest.
        running_ext += 1
        add_txn(
            savings,
            28,
            offset,
            Decimal(f"{RNG.uniform(28, 48):.2f}"),
            m_broker,
            "INTEREST PAYMENT",
            c_interest,
            external_id=f"seed-int-{running_ext}",
        )

        # ---- Monthly balance snapshots (current month only when the day has passed) ----
        snap_day = _d(27, offset)
        if not (offset == 0 and snap_day > date.today() - timedelta(days=1)):
            checking_bal = (
                Decimal("8200.00")
                + Decimal(offset + months) * Decimal("180.00")
                + Decimal(f"{RNG.uniform(-120, 120):.2f}")
            )
            savings_bal = Decimal("15000.00") + Decimal(offset + months) * Decimal("830.00")
            cc_bal = Decimal(f"-{RNG.uniform(700, 1400):.2f}")
            db.add(
                AccountBalanceSnapshot(
                    account_id=checking.id,
                    as_of_date=snap_day,
                    balance=checking_bal,
                    source="seed",
                    import_batch_id=batch.id,
                )
            )
            db.add(
                AccountBalanceSnapshot(
                    account_id=savings.id,
                    as_of_date=snap_day,
                    balance=savings_bal,
                    source="seed",
                    import_batch_id=batch.id,
                )
            )
            db.add(
                AccountBalanceSnapshot(
                    account_id=credit.id,
                    as_of_date=snap_day,
                    balance=cc_bal,
                    source="seed",
                    import_batch_id=batch.id,
                )
            )

    # Current balances for the "today" view.
    checking.current_balance = Decimal("9450.00")
    savings.current_balance = Decimal("26400.00")
    credit.current_balance = Decimal("-920.00")
    brokerage.current_balance = Decimal("51000.00")

    # ---- Investments ---------------------------------------------------------
    vti = InvestmentSecurity(
        household_id=household.id,
        ticker="VTI",
        name="Vanguard Total Stock Market ETF",
        asset_class="us_equity",
        security_type="etf",
    )
    vxus = InvestmentSecurity(
        household_id=household.id,
        ticker="VXUS",
        name="Vanguard Total International ETF",
        asset_class="intl_equity",
        security_type="etf",
    )
    bnd = InvestmentSecurity(
        household_id=household.id,
        ticker="BND",
        name="Vanguard Total Bond Market ETF",
        asset_class="bonds",
        security_type="etf",
    )
    mmf = InvestmentSecurity(
        household_id=household.id,
        ticker="VMFXX",
        name="Vanguard Federal Money Market Fund",
        asset_class="cash",
        security_type="mmf",
    )
    db.add_all([vti, vxus, bnd, mmf])
    db.flush()

    # Monthly buys + drift in prices; snapshots at each month end.
    prices = {"vti": 240.0, "vxus": 58.0, "bnd": 72.0}
    qty = {"vti": 60.0, "vxus": 120.0, "bnd": 200.0}
    for offset in range(-months, 0):
        # Contribution buys each month (brokerage cash -> securities).
        buys = [
            (vti, 800.0 / prices["vti"], prices["vti"]),
            (vxus, 200.0 / prices["vxus"], prices["vxus"]),
            (bnd, 200.0 / prices["bnd"], prices["bnd"]),
        ]
        for sec, shares, price in buys:
            running_ext += 1
            db.add(
                InvestmentTransaction(
                    household_id=household.id,
                    account_id=brokerage.id,
                    security_id=sec.id,
                    trade_date=_d(10, offset),
                    type="buy",
                    quantity=Decimal(str(round(shares, 6))),
                    price=Decimal(str(round(price, 4))),
                    amount=Decimal(str(round(-shares * price, 2))),
                    source_transaction_id=f"seed-buy-{running_ext}",
                    import_batch_id=batch.id,
                )
            )
            qty[sec.ticker.lower()] += shares

        # Dividends quarterly.
        if offset % 3 == 0:
            running_ext += 1
            db.add(
                InvestmentTransaction(
                    household_id=household.id,
                    account_id=brokerage.id,
                    security_id=mmf.id,
                    trade_date=_d(21, offset),
                    type="dividend",
                    amount=Decimal(f"{RNG.uniform(60, 110):.2f}"),
                    source_transaction_id=f"seed-div-{running_ext}",
                    import_batch_id=batch.id,
                )
            )

        # Price drift (random walk with upward bias).
        for ticker in prices:
            prices[ticker] *= 1 + RNG.uniform(-0.03, 0.05)

        # Month-end holdings snapshots.
        for sec, price_key in [(vti, "vti"), (vxus, "vxus"), (bnd, "bnd")]:
            q = qty[sec.ticker.lower()]
            p = prices[price_key]
            db.add(
                InvestmentHoldingSnapshot(
                    account_id=brokerage.id,
                    security_id=sec.id,
                    as_of_date=_d(27, offset),
                    quantity=Decimal(str(round(q, 6))),
                    price=Decimal(str(round(p, 4))),
                    market_value=Decimal(str(round(q * p, 2))),
                    source="seed",
                    import_batch_id=batch.id,
                )
            )
        db.add(
            InvestmentHoldingSnapshot(
                account_id=brokerage.id,
                security_id=mmf.id,
                as_of_date=_d(27, offset),
                quantity=Decimal("1200.00"),
                price=Decimal("1.00"),
                market_value=Decimal("1200.00"),
                source="seed",
                import_batch_id=batch.id,
            )
        )
        db.add(
            AccountBalanceSnapshot(
                account_id=brokerage.id,
                as_of_date=_d(27, offset),
                balance=Decimal(
                    str(
                        round(
                            sum(
                                qty[s.ticker.lower()] * prices[s.ticker.lower()]
                                for s in [vti, vxus, bnd]
                            )
                            + 1200.0,
                            2,
                        )
                    )
                ),
                source="seed",
                import_batch_id=batch.id,
            )
        )

    # ---- Planning tables --------------------------------------------------------
    # The profile is what the advisor reads for age, horizon, and risk budget.
    # Goals are linked to the account that actually holds the money; without a
    # link the goal-progress analytic cannot measure progress or a monthly need.
    db.add(
        HouseholdProfile(
            household_id=household.id,
            birth_year=1987,
            retirement_age=65,
            risk_tolerance="moderate",
            dependents=1,
            checking_buffer_months=Decimal("1.0"),
            target_emergency_months=Decimal("6.0"),
            notes="Demo profile: one dependent, 26 years to a planned retirement at 65.",
        )
    )
    # Labels only annotate sleeves the household already holds; the advisor
    # never proposes a fund. These mirror the seeded securities above.
    for sleeve, ticker in (
        ("us_equity", "VTI"),
        ("intl_equity", "VXUS"),
        ("bonds", "BND"),
        ("cash", "VMFXX"),
    ):
        db.add(FundLabel(household_id=household.id, asset_class=sleeve, label=ticker))
    db.add(
        CashReservePolicy(
            household_id=household.id,
            target_months=Decimal("6.0"),
            included_account_types=[
                "checking",
                "savings",
                "money_market",
                "certificate_of_deposit",
            ],
            brokerage_cash_fraction=Decimal("0.0"),
            notes="Six months of essential expenses held in liquid accounts.",
        )
    )
    db.add(
        FinancialGoal(
            household_id=household.id,
            name="Emergency fund",
            goal_type="savings",
            target_amount=Decimal("30000.00"),
            target_date=_d(1, 12),
            account_id=savings.id,
            status="active",
        )
    )
    db.add(
        FinancialGoal(
            household_id=household.id,
            name="House down payment",
            goal_type="major_purchase",
            target_amount=Decimal("80000.00"),
            target_date=_d(1, 36),
            account_id=brokerage.id,
            status="active",
        )
    )
    db.add(
        FinancialGoal(
            household_id=household.id,
            name="Pay off credit card monthly",
            goal_type="debt_payoff",
            target_amount=Decimal("0.00"),
            status="active",
        )
    )
    for name, asset_class, pct in [
        ("US Equities", "us_equity", 0.60),
        ("International Equities", "intl_equity", 0.20),
        ("Bonds", "bonds", 0.15),
        ("Cash", "cash", 0.05),
    ]:
        db.add(
            AssetAllocationTarget(
                household_id=household.id,
                name=name,
                asset_class=asset_class,
                target_percent=Decimal(str(pct)),
            )
        )

    batch.status = "completed"
    db.commit()
    log.info("seed_complete", household=str(household.id), demo_email=settings.demo_user_email)
    return True


def main() -> None:
    configure_logging()
    db: Session = SessionLocal()
    try:
        seed(db)
    finally:
        db.close()


if __name__ == "__main__":
    main()

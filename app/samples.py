"""A made-up online store with a few patterns worth finding. Same data every time."""
from __future__ import annotations

from pathlib import Path

import numpy as np
import pandas as pd

DEMO = Path(__file__).with_name("demo")


def pokemon() -> dict[str, pd.DataFrame]:
    """All 1,025 Pokémon of generations 1 to 9, from a public domain dataset on Kaggle (see demo/SOURCE.md)."""
    return {"pokemon": pd.read_csv(DEMO / "pokemon.csv", encoding="utf-8")}


def sample_store() -> dict[str, pd.DataFrame]:
    rng = np.random.default_rng(7)
    catalogue = {
        "Coffee": [("House Blend 1kg", 24), ("Single Origin Ethiopia", 19), ("Espresso Roast", 17), ("Decaf Colombia", 18)],
        "Equipment": [("Burr Grinder", 129), ("Pour-over Kit", 48), ("Milk Frother", 39), ("Espresso Machine", 449)],
        "Accessories": [("Ceramic Cup Set", 32), ("Travel Mug", 26), ("Digital Scale", 35), ("Paper Filters 200pc", 9)],
        "Subscriptions": [("Monthly Box", 29), ("Office Plan", 95)],
    }
    margins = {"Coffee": .46, "Equipment": .24, "Accessories": .55, "Subscriptions": .38}
    rows = [(f"P{100 + i}", n, c, float(p), round(p * (1 - margins[c]), 2))
            for i, (c, n, p) in enumerate((c, n, p) for c, items in catalogue.items() for n, p in items)]
    products = pd.DataFrame(rows, columns=["product_id", "product_name", "category", "list_price", "unit_cost"])

    n_cust = 900
    countries = np.array(["Italy", "Germany", "France", "Spain", "United Kingdom"])
    channels = np.array(["Organic search", "Paid social", "Referral", "Email", "Marketplace"])
    customers = pd.DataFrame({
        "customer_id": [f"C{1000 + i}" for i in range(n_cust)],
        "country": rng.choice(countries, n_cust, p=[.30, .26, .19, .14, .11]),
        "acquisition_channel": rng.choice(channels, n_cust, p=[.31, .27, .14, .12, .16]),
        "signup_date": pd.Timestamp("2024-01-01") + pd.to_timedelta(rng.integers(0, 640, n_cust), unit="D"),
        "customer_type": rng.choice(["Consumer", "Business"], n_cust, p=[.86, .14]),
    })

    n = 7200
    days = pd.date_range("2024-01-01", "2025-12-31")
    t = np.arange(len(days))
    month = days.month.to_numpy()
    season = np.select([month == 11, month == 12, np.isin(month, [7, 8])], [1.55, 1.75, .78], 1.0)
    weight = (1 + t / len(t) * .75) * season * np.where(days.day_of_week >= 5, 1.2, 1.0)
    order_day = np.sort(rng.choice(t, n, p=weight / weight.sum()))
    who = rng.integers(0, n_cust, n)
    country = customers["country"].to_numpy()[who]
    channel = customers["acquisition_channel"].to_numpy()[who]
    business = customers["customer_type"].to_numpy()[who] == "Business"
    popularity = np.array([14, 11, 12, 5, 5, 9, 7, 2.2, 7, 9, 5, 12, 10, 3])
    item = rng.choice(len(products), n, p=popularity / popularity.sum())
    category = products["category"].to_numpy()[item]
    qty = 1 + rng.poisson(np.where(business, 2.4, .5))
    promo = np.isin(month[order_day], [11]) | (rng.random(n) < .16)
    discount = np.where(promo, rng.choice([.1, .15, .2, .3], n, p=[.4, .3, .2, .1]), 0.0)
    price = products["list_price"].to_numpy()[item]
    revenue = np.round(price * qty * (1 - discount), 2)
    delivery = np.clip(np.round(rng.gamma(4, .9, n) + np.where(country == "United Kingdom", 3.2, 0)
                                + np.where(month[order_day] == 12, 1.8, 0)), 1, None).astype(int)
    # Late parcels and marketplace orders of equipment come back more often.
    p_return = .035 + .018 * np.clip(delivery - 4, 0, None) + np.where((channel == "Marketplace") & (category == "Equipment"), .16, 0)
    returned = rng.random(n) < np.clip(p_return, 0, .6)
    rating = np.clip(np.round(rng.normal(4.45, .7, n) - .16 * np.clip(delivery - 3, 0, None) - returned * .9), 1, 5)
    rating[rng.random(n) < .38] = np.nan
    orders = pd.DataFrame({
        "order_id": np.arange(50001, 50001 + n),
        "order_date": days[order_day],
        "customer_id": customers["customer_id"].to_numpy()[who],
        "product_id": products["product_id"].to_numpy()[item],
        "quantity": qty,
        "discount": discount,
        "revenue": revenue,
        "delivery_days": delivery,
        "returned": returned,
        "rating": rating,
    })
    return {"orders": orders, "customers": customers, "products": products}

from datetime import datetime, timezone

import pandas as pd
import streamlit as st
from supabase import create_client

st.set_page_config(page_title="Lager & Beställning", page_icon="📦", layout="wide")

st.title("📦 Lager & Beställning")
st.caption("Intern produkt- och beställningsöversikt")


def show_error(where, e):
    st.error(f"Fel vid: {where}")
    st.code(
        f"Typ: {type(e).__name__}\n"
        f"Meddelande: {getattr(e, 'message', None) or str(e)}\n"
        f"Kod: {getattr(e, 'code', None)}\n"
        f"Detaljer: {getattr(e, 'details', None)}\n"
        f"Tips: {getattr(e, 'hint', None)}"
    )
    st.stop()


try:
    url = st.secrets["supabase"]["url"]
    key = st.secrets["supabase"]["anon_key"]
except Exception as e:
    show_error("läsa Secrets", e)

try:
    supabase = create_client(url, key)
except Exception as e:
    show_error("skapa Supabase-anslutning", e)

try:
    response = (
        supabase.table("products")
        .select(
            "id, article_number, name, stock_quantity, reorder_point, "
            "seasonal_demand_v48_v3, is_ordered, suppliers(name)"
        )
        .eq("is_active", True)
        .order("article_number")
        .execute()
    )
except Exception as e:
    show_error("hämta produkter", e)

products = pd.DataFrame(response.data)

if products.empty:
    st.info("Anslutningen fungerar, men det finns inga produkter ännu.")
    st.stop()


def get_status(row):
    if row["is_ordered"]:
        return "Beställd"
    if row["stock_quantity"] == 0:
        return "Slut"
    if row["stock_quantity"] <= row["reorder_point"]:
        return "Beställ snart"
    return "OK"


products["Status"] = products.apply(get_status, axis=1)
products["Leverantör"] = products["suppliers"].apply(
    lambda x: x["name"] if isinstance(x, dict) else ""
)
products["Brist v48–v3"] = (
    products["seasonal_demand_v48_v3"] - products["stock_quantity"]
).clip(lower=0)

c1, c2, c3 = st.columns(3)
c1.metric("Produkter", len(products))
c2.metric("Behöver beställas", int((products["Status"] == "Beställ snart").sum()))
c3.metric("Beställda", int((products["Status"] == "Beställd").sum()))

search = st.text_input("Sök", placeholder="Artikelnummer, produkt eller leverantör")
view = products
if search:
    mask = (
        products["article_number"].str.contains(search, case=False, na=False)
        | products["name"].str.contains(search, case=False, na=False)
        | products["Leverantör"].str.contains(search, case=False, na=False)
    )
    view = products[mask]

st.dataframe(
    view[
        [
            "article_number", "name", "Leverantör", "stock_quantity",
            "reorder_point", "Status", "Brist v48–v3", "is_ordered",
        ]
    ].rename(
        columns={
            "article_number": "Artikelnummer",
            "name": "Produkt",
            "stock_quantity": "Lager",
            "reorder_point": "Beställningspunkt",
            "is_ordered": "Beställt",
        }
    ),
    use_container_width=True,
    hide_index=True,
)

st.divider()
st.subheader("Uppdatera lagersaldo")

options = (view["article_number"] + " — " + view["name"]).tolist()
if options:
    chosen = st.selectbox("Välj produkt", options)
    row = view[view["article_number"] == chosen.split(" — ")[0]].iloc[0]
    old = int(row["stock_quantity"])

    a, b, c = st.columns(3)
    a.metric("Nuvarande lager", old)
    new = b.number_input("Nytt lagersaldo", min_value=0, value=old, step=1)
    reason = c.selectbox(
        "Orsak", ["Inventering", "Mottaget", "Justering", "Kasserat", "Annat"]
    )
    comment = st.text_input("Kommentar", placeholder="Valfritt")

    if st.button("Spara lagerändring"):
        try:
            now = datetime.now(timezone.utc).isoformat()
            supabase.table("products").update(
                {"stock_quantity": int(new), "updated_at": now}
            ).eq("id", row["id"]).execute()
            supabase.table("stock_history").insert(
                {
                    "product_id": row["id"],
                    "previous_quantity": old,
                    "new_quantity": int(new),
                    "change_quantity": int(new) - old,
                    "reason": reason,
                    "comment": comment,
                }
            ).execute()
            st.success(f"Lager uppdaterat: {old} → {int(new)}")
            st.rerun()
        except Exception as e:
            show_error("spara lagerändring", e)    

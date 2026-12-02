import os
import streamlit as st
import pandas as pd
from supabase import create_client, Client

st.set_page_config(
    page_title="Lager & Beställning",
    page_icon="📦",
    layout="wide"
)

TURQUOISE = "#14B8A6"
DARK_TURQUOISE = "#0B6E6E"
TEXT = "#0F172A"
BACKGROUND = "#F7FBFA"

st.markdown(
    f"""
    <style>
      .stApp {{ background-color: {BACKGROUND}; color: {TEXT}; }}
      h1, h2, h3 {{ color: {DARK_TURQUOISE}; }}
      .stButton > button {{
        background-color: {DARK_TURQUOISE};
        color: white;
        border-radius: 8px;
        border: none;
      }}
      .status-ok {{ color: #16A34A; font-weight: 600; }}
      .status-order {{ color: #F59E0B; font-weight: 600; }}
      .status-out {{ color: #DC2626; font-weight: 600; }}
      .status-ordered {{ color: {DARK_TURQUOISE}; font-weight: 600; }}
    </style>
    """,
    unsafe_allow_html=True
)

@st.cache_resource
def get_client() -> Client:
    url = st.secrets["supabase"]["url"]
    key = st.secrets["supabase"]["anon_key"]
    return create_client(url, key)

supabase = get_client()

st.title("📦 Lager & Beställning")
st.caption("Intern produkt- och beställningsöversikt")

@st.cache_data(ttl=30)
def load_products():
    response = (
        supabase.table("products")
        .select(
            "id, article_number, name, stock_quantity, reorder_point, "
            "seasonal_demand_v48_v3, is_ordered, order_date, "
            "expected_delivery_date, suppliers(name), "
            "orderer:users!products_orderer_id_fkey(full_name), "
            "backup_orderer:users!products_backup_orderer_id_fkey(full_name)"
        )
        .eq("is_active", True)
        .order("article_number")
        .execute()
    )
    return pd.DataFrame(response.data)

products = load_products()

if products.empty:
    st.info("Inga produkter har lagts till ännu.")
    st.stop()

def get_status(row):
    if row["is_ordered"]:
        return "Beställd"
    if row["stock_quantity"] == 0:
        return "Slut"
    if row["stock_quantity"] <= row["reorder_point"]:
        return "Beställ snart"
    return "OK"

def get_shortage(row):
    shortage = (
        row["seasonal_demand_v48_v3"]
        - row["stock_quantity"]
    )
    return max(shortage, 0)

products["status"] = products.apply(get_status, axis=1)
products["beräknad_brist_v48_v3"] = products.apply(get_shortage, axis=1)
products["leverantör"] = products["suppliers"].apply(
    lambda x: x["name"] if isinstance(x, dict) else ""
)
products["beställare"] = products["orderer"].apply(
    lambda x: x["full_name"] if isinstance(x, dict) else ""
)

col1, col2, col3 = st.columns([3, 1, 1])

with col1:
    search = st.text_input(
        "Sök",
        placeholder="Artikelnummer, produktnamn eller leverantör"
    )

with col2:
    status_filter = st.selectbox(
        "Status",
        ["Alla", "OK", "Beställ snart", "Beställd", "Slut"]
    )

with col3:
    supplier_filter = st.selectbox(
        "Leverantör",
        ["Alla"] + sorted(products["leverantör"].dropna().unique().tolist())
    )

filtered = products.copy()

if search:
    mask = (
        filtered["article_number"].str.contains(search, case=False, na=False)
        | filtered["name"].str.contains(search, case=False, na=False)
        | filtered["leverantör"].str.contains(search, case=False, na=False)
    )
    filtered = filtered[mask]

if status_filter != "Alla":
    filtered = filtered[filtered["status"] == status_filter]

if supplier_filter != "Alla":
    filtered = filtered[filtered["leverantör"] == supplier_filter]

st.metric("Produkter", len(products))
st.metric("Behöver beställas", len(products[products["status"] == "Beställ snart"]))
st.metric("Beställda", len(products[products["status"] == "Beställd"]))

st.dataframe(
    filtered[
        [
            "article_number",
            "name",
            "leverantör",
            "stock_quantity",
            "reorder_point",
            "status",
            "beräknad_brist_v48_v3",
            "beställare",
            "is_ordered"
        ]
    ].rename(
        columns={
            "article_number": "Artikelnummer",
            "name": "Produkt",
            "leverantör": "Leverantör",
            "stock_quantity": "Lager",
            "reorder_point": "Beställningspunkt",
            "status": "Status",
            "beräknad_brist_v48_v3": "Brist v48–v3",
            "beställare": "Beställare",
            "is_ordered": "Beställt"
        }
    ),
    use_container_width=True,
    hide_index=True,
    column_config={
        "Beställt": st.column_config.CheckboxColumn(
            "Beställt",
            disabled=True
        )
    }
)

st.divider()
st.subheader("Uppdatera lagersaldo")

product_options = (
    filtered["article_number"] + " — " + filtered["name"]
).tolist()

selected_product = st.selectbox(
    "Välj produkt",
    product_options
)

if selected_product:
    selected_id = selected_product.split(" — ")[0]
    product = products[products["article_number"] == selected_id].iloc[0]

    col_a, col_b, col_c = st.columns(3)

    with col_a:
        st.metric("Nuvarande lager", product["stock_quantity"])

    with col_b:
        new_quantity = st.number_input(
            "Nytt lagersaldo",
            min_value=0,
            value=int(product["stock_quantity"]),
            step=1
        )

    with col_c:
        reason = st.selectbox(
            "Orsak",
            ["Inventering", "Mottaget", "Justering", "Kasserat", "Annat"]
        )

    comment = st.text_input("Kommentar", placeholder="Valfritt")

    if st.button("Spara lagerändring"):
        previous = int(product["stock_quantity"])
        change = int(new_quantity) - previous

        supabase.table("products").update(
            {
                "stock_quantity": int(new_quantity),
                "updated_at": "now()"
            }
        ).eq("id", product["id"]).execute()

        supabase.table("stock_history").insert(
            {
                "product_id": product["id"],
                "previous_quantity": previous,
                "new_quantity": int(new_quantity),
                "change_quantity": change,
                "reason": reason,
                "comment": comment
            }
        ).execute()

        st.success(
            f"Lager uppdaterat: {previous} → {new_quantity}"
        )
        st.cache_data.clear()
        st.rerun()  

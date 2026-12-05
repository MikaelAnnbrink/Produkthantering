import io
from datetime import datetime, timezone

import pandas as pd
import streamlit as st
from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import getSampleStyleSheet
from reportlab.lib.units import mm
from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle
from supabase import create_client

st.set_page_config(page_title="Lager & Beställning", page_icon="📦", layout="wide")
st.title("📦 Lager & Beställning")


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
    supabase = create_client(
        st.secrets["supabase"]["url"], st.secrets["supabase"]["anon_key"]
    )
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


def get_status(r):
    if r["is_ordered"]:
        return "Beställd"
    if r["stock_quantity"] == 0:
        return "Slut"
    if r["stock_quantity"] <= r["reorder_point"]:
        return "Beställ snart"
    return "OK"


products["Status"] = products.apply(get_status, axis=1)
products["Leverantör"] = products["suppliers"].apply(
    lambda x: x["name"] if isinstance(x, dict) else ""
)

tab1, tab2, tab3, tab4 = st.tabs(
    ["Översikt", "Redigera", "Inventeringslista", "Inställningar"]
)

with tab1:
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
            ["article_number", "name", "Leverantör", "stock_quantity",
             "reorder_point", "seasonal_demand_v48_v3", "Status"]
        ].rename(
            columns={
                "article_number": "Artikelnummer",
                "name": "Produkt",
                "stock_quantity": "Lager",
                "reorder_point": "Beställningspunkt",
                "seasonal_demand_v48_v3": "Behov v48–v3",
            }
        ),
        use_container_width=True,
        hide_index=True,
    )

with tab2:
    st.write("Klicka i en cell för att ändra. Tryck sedan på **Spara ändringar**.")
    cols = ["article_number", "name", "stock_quantity", "reorder_point",
            "seasonal_demand_v48_v3", "is_ordered"]
    base = products[["id"] + cols].set_index("id")
    edited = st.data_editor(
        base,
        hide_index=True,
        use_container_width=True,
        column_config={
            "article_number": st.column_config.TextColumn("Artikelnummer"),
            "name": st.column_config.TextColumn("Produkt"),
            "stock_quantity": st.column_config.NumberColumn("Lager", min_value=0, step=1),
            "reorder_point": st.column_config.NumberColumn("Beställningspunkt", min_value=0, step=1),
            "seasonal_demand_v48_v3": st.column_config.NumberColumn("Behov v48–v3", min_value=0, step=1),
            "is_ordered": st.column_config.CheckboxColumn("Beställd"),
        },
        key="editor",
    )
    if st.button("Spara ändringar", type="primary"):
        try:
            n = 0
            for pid in edited.index:
                new, old = edited.loc[pid], base.loc[pid]
                if new.equals(old):
                    continue
                payload = {
                    "article_number": str(new["article_number"]),
                    "name": str(new["name"]),
                    "stock_quantity": int(new["stock_quantity"]),
                    "reorder_point": int(new["reorder_point"]),
                    "seasonal_demand_v48_v3": int(new["seasonal_demand_v48_v3"]),
                    "is_ordered": bool(new["is_ordered"]),
                    "updated_at": datetime.now(timezone.utc).isoformat(),
                }
                supabase.table("products").update(payload).eq("id", pid).execute()
                if int(new["stock_quantity"]) != int(old["stock_quantity"]):
                    supabase.table("stock_history").insert(
                        {
                            "product_id": pid,
                            "previous_quantity": int(old["stock_quantity"]),
                            "new_quantity": int(new["stock_quantity"]),
                            "change_quantity": int(new["stock_quantity"]) - int(old["stock_quantity"]),
                            "reason": "Redigering",
                            "comment": "",
                        }
                    ).execute()
                n += 1
            st.success(f"{n} produkt(er) uppdaterade.")
            if n:
                st.rerun()
        except Exception as e:
            show_error("spara ändringar", e)

with tab3:
    st.write("Skapar en PDF att skriva ut och fylla i för hand vid inventering.")
    sorted_p = products.sort_values("article_number")

    def make_pdf(df):
        buf = io.BytesIO()
        doc = SimpleDocTemplate(buf, pagesize=A4, leftMargin=12*mm, rightMargin=12*mm,
                                topMargin=12*mm, bottomMargin=12*mm)
        styles = getSampleStyleSheet()
        story = [
            Paragraph("Inventeringslista", styles["Title"]),
            Paragraph(f"Utskriven {datetime.now().strftime('%Y-%m-%d %H:%M')}   "
                      "Inventerad av: ____________________", styles["Normal"]),
            Spacer(1, 6*mm),
        ]
        data = [["Art.nr", "Produkt", "Systemsaldo", "Räknat antal", "Anmärkning"]]
        for _, r in df.iterrows():
            data.append([
                str(r["article_number"]),
                Paragraph(str(r["name"]), styles["BodyText"]),
                str(int(r["stock_quantity"])),
                "",
                "",
            ])
        t = Table(data, colWidths=[28*mm, 62*mm, 25*mm, 30*mm, 41*mm],
                  rowHeights=[8*mm] + [10*mm] * (len(data) - 1), repeatRows=1)
        t.setStyle(TableStyle([
            ("GRID", (0, 0), (-1, -1), 0.5, colors.black),
            ("BACKGROUND", (0, 0), (-1, 0), colors.lightgrey),
            ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
            ("FONTSIZE", (0, 0), (-1, -1), 9),
        ]))
        story.append(t)
        doc.build(story)
        return buf.getvalue()

    st.download_button(
        "⬇️ Ladda ner inventeringslista (PDF)",
        data=make_pdf(sorted_p),
        file_name=f"inventering_{datetime.now().strftime('%Y-%m-%d')}.pdf",
        mime="application/pdf",
    )

with tab4:
    st.subheader("Mail vid beställningspunkt")
    try:
        res = supabase.table("app_settings").select("value").eq("key", "alert_email").execute()
        current = res.data[0]["value"] if res.data else ""
    except Exception as e:
        show_error("läsa inställningar", e)
    email = st.text_input("Skicka beställningsmail till", value=current,
                          placeholder="namn@foretag.se")
    if st.button("Spara mailadress"):
        try:
            supabase.table("app_settings").upsert(
                {"key": "alert_email", "value": email}
            ).execute()
            st.success("Mailadressen är sparad.")
        except Exception as e:
            show_error("spara mailadress", e)
    st.caption("Själva utskicket av mail kopplas in i nästa steg.")    

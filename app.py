import io
from datetime import datetime, timezone
from urllib.parse import quote
from zoneinfo import ZoneInfo

import pandas as pd
import streamlit as st
from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import getSampleStyleSheet
from reportlab.lib.units import mm
from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle
from supabase import create_client

st.set_page_config(page_title="Lager & Beställning", page_icon="📦", layout="wide")

st.markdown(
    """
    <style>
    .banner {
        background: linear-gradient(90deg, #40E0D0 0%, #9AF0E6 100%);
        border-radius: 14px;
        padding: 18px 26px;
        margin-bottom: 14px;
        color: #0B3B38;
    }
    .banner h1 { margin: 0; padding: 0; color: #0B3B38 !important; font-size: 2rem; }
    .banner p { margin: 4px 0 0 0; color: #0B3B38; opacity: 0.8; }
    h2, h3 { color: #0E7C72 !important; }
    [data-testid="stMetric"] {
        background: #FFFFFF;
        border: 1px solid #BFF3EE;
        border-left: 6px solid #40E0D0;
        border-radius: 10px;
        padding: 12px 16px;
        box-shadow: 0 1px 4px rgba(64, 224, 208, 0.25);
    }
    .stTabs [data-baseweb="tab-list"] { gap: 6px; }
    .stTabs [aria-selected="true"] {
        background: #E8FBF9;
        border-radius: 8px 8px 0 0;
        border-bottom: 3px solid #40E0D0;
    }
    </style>
    """,
    unsafe_allow_html=True,
)

NONE = "(ingen)"
SUP_COLS = ["id", "name", "email", "website", "username", "password"]
TEAL = colors.HexColor("#40E0D0")
TEAL_LIGHT = colors.HexColor("#E8FBF9")
TEAL_DARK = colors.HexColor("#0B3B38")

local_now = datetime.now(ZoneInfo("Europe/Stockholm")).strftime("%Y-%m-%d %H:%M")
st.markdown(
    f'<div class="banner"><h1>📦 Lager & Beställning</h1>'
    f"<p>Intern produkt- och beställningsöversikt · uppdaterad {local_now}</p></div>",
    unsafe_allow_html=True,
)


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


def py(v):
    return v.item() if hasattr(v, "item") else v


def now():
    return datetime.now(timezone.utc).isoformat()


def clean(v):
    if v is None or (not isinstance(v, str) and pd.isna(v)):
        return None
    v = str(v).strip()
    return v or None


def norm_url(u):
    u = clean(u)
    if not u:
        return None
    return u if u.startswith(("http://", "https://")) else "https://" + u


STATUS_COLORS = {
    "OK": "background-color: #DDF7F3",
    "Beställ snart": "background-color: #FFF1C2",
    "Slut": "background-color: #FAD4D0",
    "Beställd": "background-color: #D6E6FA",
}


def color_status(v):
    return STATUS_COLORS.get(v, "")


def style_status(df):
    sty = df.style
    fn = getattr(sty, "map", None) or sty.applymap
    return fn(color_status, subset=["Status"])


try:
    supabase = create_client(
        st.secrets["supabase"]["url"], st.secrets["supabase"]["anon_key"]
    )
    sup_rows = (
        supabase.table("suppliers")
        .select(", ".join(SUP_COLS))
        .order("name")
        .execute()
        .data
    )
    prod_rows = (
        supabase.table("products")
        .select("id, article_number, name, supplier_id, stock_quantity, "
                "reorder_point, seasonal_demand_v48_v3, is_ordered, alert_email")
        .eq("is_active", True)
        .order("article_number")
        .execute()
        .data
    )
    gres = supabase.table("app_settings").select("value").eq("key", "alert_email").execute()
    global_email = gres.data[0]["value"] if gres.data else ""
except Exception as e:
    show_error("hämta data", e)

try:
    hist_rows = (
        supabase.table("stock_history")
        .select("product_id, previous_quantity, new_quantity, change_quantity, "
                "reason, created_at")
        .order("created_at", desc=True)
        .limit(8)
        .execute()
        .data
    )
except Exception:
    hist_rows = None

suppliers = pd.DataFrame(sup_rows, columns=SUP_COLS)
id_to_name = {py(r["id"]): r["name"] for r in sup_rows}
sup_email = {py(r["id"]): clean(r.get("email")) for r in sup_rows}
name_to_id = {v: k for k, v in id_to_name.items()}
sup_options = [NONE] + list(id_to_name.values())
prod_by_id = {py(r["id"]): r for r in prod_rows}

products = pd.DataFrame(
    prod_rows,
    columns=["id", "article_number", "name", "supplier_id", "stock_quantity",
             "reorder_point", "seasonal_demand_v48_v3", "is_ordered", "alert_email"],
)
products["Leverantör"] = products["supplier_id"].apply(
    lambda x: id_to_name.get(py(x), NONE) if pd.notna(x) else NONE
)


def effective_email(r):
    own = clean(r["alert_email"])
    if own:
        return own
    if pd.notna(r["supplier_id"]):
        s = sup_email.get(py(r["supplier_id"]))
        if s:
            return s
    return clean(global_email) or ""


def get_status(r):
    if r["is_ordered"]:
        return "Beställd"
    if r["stock_quantity"] == 0:
        return "Slut"
    if r["stock_quantity"] <= r["reorder_point"]:
        return "Beställ snart"
    return "OK"


if not products.empty:
    products["Status"] = products.apply(get_status, axis=1)
    products["Mailas till"] = products.apply(effective_email, axis=1)


def supplier_card(sid, key):
    s = next((r for r in sup_rows if py(r["id"]) == py(sid)), None)
    if s is None:
        st.info("Produkten har ingen leverantör kopplad.")
        return
    with st.container(border=True):
        st.markdown(f"### 🏭 {s['name']}")
        c1, c2 = st.columns(2)
        url = norm_url(s.get("website"))
        if url:
            c1.link_button("🌐 Öppna hemsida", url)
            c1.caption(url)
        else:
            c1.write("Hemsida: –")
        c1.write(f"Mail vid beställning: {clean(s.get('email')) or '–'}")
        c2.write(f"Användarnamn: {clean(s.get('username')) or '–'}")
        if c2.checkbox("Visa lösenord", key=f"pw_{key}"):
            c2.code(clean(s.get("password")) or "–", language=None)

        st.markdown("**Att beställa**")
        if products.empty:
            st.caption("Inga produkter.")
            return
        lp = products[products["supplier_id"].apply(
            lambda x: pd.notna(x) and py(x) == py(s["id"]))]
        need = lp[lp["Status"].isin(["Beställ snart", "Slut"])].reset_index(drop=True)
        done = int((lp["Status"] == "Beställd").sum())
        if done:
            st.caption(f"{done} produkt(er) är redan markerade som beställda.")
        if need.empty:
            st.success("Inget behöver beställas från den här leverantören just nu.")
            return

        ord_df = pd.DataFrame({
            "Artikelnummer": need["article_number"],
            "Produkt": need["name"],
            "Lager": need["stock_quantity"],
            "Beställningspunkt": need["reorder_point"],
            "Antal att beställa": [
                max(int(d) - int(l), int(rp) - int(l), 0)
                for d, l, rp in zip(need["seasonal_demand_v48_v3"],
                                    need["stock_quantity"], need["reorder_point"])
            ],
        })
        st.caption("Förslag: det största av behov v48–v3 och beställningspunkt, "
                   "minus lagersaldot. Ändra antalet vid behov.")
        ed = st.data_editor(
            ord_df,
            hide_index=True,
            use_container_width=True,
            disabled=["Artikelnummer", "Produkt", "Lager", "Beställningspunkt"],
            column_config={
                "Antal att beställa": st.column_config.NumberColumn(min_value=0, step=1)
            },
            key=f"ord_{key}",
        )
        chosen = ed[ed["Antal att beställa"] > 0]
        lines = [
            f"{int(r['Antal att beställa'])} st  {r['Artikelnummer']}  {r['Produkt']}"
            for _, r in chosen.iterrows()
        ]
        body = "Hej,\n\nVi vill beställa:\n\n" + "\n".join(lines) + "\n\nMvh"
        st.code(body, language=None)
        b1, b2 = st.columns(2)
        if lines:
            to = clean(s.get("email")) or ""
            b1.link_button(
                "✉️ Skapa mail",
                f"mailto:{to}?subject={quote('Beställning')}&body={quote(body)}",
            )
        if b2.button("✅ Markera som beställda", key=f"mark_{key}", disabled=not lines):
            try:
                for i in chosen.index:
                    supabase.table("products").update(
                        {"is_ordered": True, "updated_at": now()}
                    ).eq("id", py(need.loc[i, "id"])).execute()
                st.success(f"{len(chosen)} produkt(er) markerade som beställda.")
                st.rerun()
            except Exception as e:
                show_error("markera som beställda", e)


tab1, tab2, tab3, tab4, tab5 = st.tabs(
    ["Översikt", "Produkter", "Leverantörer", "Inventering", "Inställningar"]
)

with tab1:
    if products.empty:
        st.info("Inga produkter ännu. Lägg till den första under fliken Produkter.")
    else:
        m1, m2, m3, m4 = st.columns(4)
        m1.metric("Produkter", len(products))
        m2.metric("Behöver beställas", int((products["Status"] == "Beställ snart").sum()))
        m3.metric("Slut", int((products["Status"] == "Slut").sum()))
        m4.metric("Beställda", int((products["Status"] == "Beställd").sum()))

        left, right = st.columns(2)
        with left:
            st.subheader("🛒 Att beställa nu")
            todo = products[products["Status"].isin(["Beställ snart", "Slut"])]
            if todo.empty:
                st.success("Allt ser bra ut, inget behöver beställas.")
            else:
                todo_view = todo.sort_values(["Leverantör", "article_number"])[
                    ["article_number", "name", "Leverantör", "stock_quantity", "Status"]
                ].rename(columns={"article_number": "Artikelnummer", "name": "Produkt",
                                  "stock_quantity": "Lager"})
                st.dataframe(style_status(todo_view), use_container_width=True,
                             hide_index=True)
        with right:
            st.subheader("🕒 Senaste lagerändringar")
            if hist_rows is None:
                st.caption("Historiken kunde inte hämtas.")
            elif not hist_rows:
                st.caption("Inga lagerändringar ännu.")
            else:
                rows = []
                for h in hist_rows:
                    p = prod_by_id.get(py(h["product_id"]))
                    rows.append({
                        "Tid": str(h.get("created_at") or "")[:16].replace("T", " "),
                        "Produkt": (f"{p['article_number']} {p['name']}" if p else "(arkiverad)"),
                        "Före": h.get("previous_quantity"),
                        "Efter": h.get("new_quantity"),
                        "Orsak": h.get("reason"),
                    })
                st.dataframe(pd.DataFrame(rows), use_container_width=True,
                             hide_index=True)

        st.divider()
        st.subheader("Alla produkter")
        search = st.text_input("Sök", placeholder="Artikelnummer, produkt eller leverantör")
        view = products
        if search:
            mask = (
                products["article_number"].str.contains(search, case=False, na=False)
                | products["name"].str.contains(search, case=False, na=False)
                | products["Leverantör"].str.contains(search, case=False, na=False)
            )
            view = products[mask]
        view = view.reset_index(drop=True)
        st.caption("Klicka på en rad (rutan till vänster) för att se leverantörens sida.")
        ov = view[["article_number", "name", "Leverantör", "stock_quantity",
                   "reorder_point", "seasonal_demand_v48_v3", "Status", "Mailas till"]].rename(
            columns={
                "article_number": "Artikelnummer", "name": "Produkt",
                "stock_quantity": "Lager", "reorder_point": "Beställningspunkt",
                "seasonal_demand_v48_v3": "Behov v48–v3",
            }
        )
        event = st.dataframe(
            style_status(ov),
            use_container_width=True,
            hide_index=True,
            on_select="rerun",
            selection_mode="single-row",
            key="overview_table",
        )
        sel = event.selection.rows if event and event.selection else []
        if sel and sel[0] < len(view):
            chosen_row = view.iloc[sel[0]]
            if pd.notna(chosen_row["supplier_id"]):
                supplier_card(chosen_row["supplier_id"], "overview")
            else:
                st.info("Produkten har ingen leverantör kopplad.")

with tab2:
    edit_mode = st.toggle("✏️ Redigeringsläge", value=False, key="edit_mode")

    if products.empty:
        st.info("Inga produkter ännu.")
    elif not edit_mode:
        st.caption("Klicka på en leverantör i tabellen för att öppna beställningsunderlaget. "
                   "Slå på Redigeringsläge för att ändra produkter.")
        disp = products.sort_values("article_number").reset_index(drop=True)
        shown = disp[["article_number", "name", "Leverantör", "stock_quantity",
                      "reorder_point", "Status"]].rename(
            columns={
                "article_number": "Artikelnummer", "name": "Produkt",
                "stock_quantity": "Lager", "reorder_point": "Beställningspunkt",
            }
        )
        ev = st.dataframe(
            style_status(shown),
            use_container_width=True,
            hide_index=True,
            on_select="rerun",
            selection_mode="single-cell",
            key="prod_cell_table",
        )
        cells = []
        if ev and ev.selection:
            cells = getattr(ev.selection, "cells", None) or ev.selection.get("cells", [])
        if cells:
            r, c = cells[0][0], cells[0][1]
            if c == "Leverantör" and r < len(disp):
                row = disp.iloc[r]
                if pd.notna(row["supplier_id"]):
                    supplier_card(row["supplier_id"], "prodcell")
                else:
                    st.info("Produkten har ingen leverantör kopplad.")
    else:
        st.subheader("Ändra produkter")
        st.write("Ändra direkt i tabellen. Kryssa i **Ta bort** för att arkivera en produkt. "
                 "Lämna mailfältet tomt för att använda leverantörens adress. "
                 "Tryck sedan på Spara.")
        cols = ["article_number", "name", "Leverantör", "stock_quantity",
                "reorder_point", "seasonal_demand_v48_v3", "is_ordered", "alert_email"]
        base = products[["id"] + cols].set_index("id")
        base["Ta bort"] = False
        edited = st.data_editor(
            base,
            hide_index=True,
            use_container_width=True,
            column_config={
                "article_number": st.column_config.TextColumn("Artikelnummer"),
                "name": st.column_config.TextColumn("Produkt"),
                "Leverantör": st.column_config.SelectboxColumn("Leverantör", options=sup_options),
                "stock_quantity": st.column_config.NumberColumn("Lager", min_value=0, step=1),
                "reorder_point": st.column_config.NumberColumn("Beställningspunkt", min_value=0, step=1),
                "seasonal_demand_v48_v3": st.column_config.NumberColumn("Behov v48–v3", min_value=0, step=1),
                "is_ordered": st.column_config.CheckboxColumn("Beställd"),
                "alert_email": st.column_config.TextColumn("Eget mail (valfritt)"),
                "Ta bort": st.column_config.CheckboxColumn("Ta bort"),
            },
            key="prod_editor",
        )
        if st.button("Spara ändringar", type="primary", key="save_prod"):
            try:
                n = 0
                for pid in edited.index:
                    new, old = edited.loc[pid], base.loc[pid]
                    if new.equals(old):
                        continue
                    key = py(pid)
                    if bool(new["Ta bort"]):
                        supabase.table("products").update(
                            {"is_active": False, "updated_at": now()}
                        ).eq("id", key).execute()
                        n += 1
                        continue
                    payload = {
                        "article_number": str(new["article_number"]),
                        "name": str(new["name"]),
                        "supplier_id": name_to_id.get(new["Leverantör"]),
                        "stock_quantity": int(new["stock_quantity"]),
                        "reorder_point": int(new["reorder_point"]),
                        "seasonal_demand_v48_v3": int(new["seasonal_demand_v48_v3"]),
                        "is_ordered": bool(new["is_ordered"]),
                        "alert_email": clean(new["alert_email"]),
                        "updated_at": now(),
                    }
                    supabase.table("products").update(payload).eq("id", key).execute()
                    if int(new["stock_quantity"]) != int(old["stock_quantity"]):
                        supabase.table("stock_history").insert({
                            "product_id": key,
                            "previous_quantity": int(old["stock_quantity"]),
                            "new_quantity": int(new["stock_quantity"]),
                            "change_quantity": int(new["stock_quantity"]) - int(old["stock_quantity"]),
                            "reason": "Redigering",
                            "comment": "",
                        }).execute()
                    n += 1
                st.success(f"{n} produkt(er) uppdaterade.")
                if n:
                    st.rerun()
            except Exception as e:
                show_error("spara produkter", e)

    st.divider()
    st.subheader("Lägg till ny produkt")
    with st.form("new_product", clear_on_submit=True):
        a, b = st.columns(2)
        art = a.text_input("Artikelnummer")
        nm = b.text_input("Produktnamn")
        sup = a.selectbox("Leverantör", sup_options)
        stock = b.number_input("Lagersaldo", min_value=0, value=0, step=1)
        rp = a.number_input("Beställningspunkt", min_value=0, value=0, step=1)
        dem = b.number_input("Behov v48–v3", min_value=0, value=0, step=1)
        pmail = a.text_input("Eget mail (valfritt, annars leverantörens)")
        if st.form_submit_button("Lägg till produkt"):
            if not art.strip() or not nm.strip():
                st.warning("Artikelnummer och produktnamn måste fyllas i.")
            else:
                try:
                    supabase.table("products").insert({
                        "article_number": art.strip(),
                        "name": nm.strip(),
                        "supplier_id": name_to_id.get(sup),
                        "stock_quantity": int(stock),
                        "reorder_point": int(rp),
                        "seasonal_demand_v48_v3": int(dem),
                        "is_ordered": False,
                        "is_active": True,
                        "alert_email": clean(pmail),
                    }).execute()
                    st.success(f"{art} tillagd.")
                    st.rerun()
                except Exception as e:
                    show_error("lägga till produkt", e)

with tab3:
    st.subheader("Leverantörer")
    st.warning("Lösenord lagras i klartext och syns för alla med appens länk "
               "tills inloggning finns. Skriv inte in riktiga lösenord ännu.")
    if suppliers.empty:
        st.info("Inga leverantörer ännu. Lägg till den första nedan.")
    else:
        spick = st.selectbox(
            "Visa leverantörens sida",
            list(id_to_name.values()),
            index=None,
            placeholder="Välj leverantör…",
            key="pick_sup",
        )
        if spick:
            supplier_card(name_to_id[spick], "suptab")
        st.divider()
        st.write("Ändra i tabellen och tryck på Spara.")
        sbase = suppliers.set_index("id")
        sbase["Ta bort"] = False
        sedit = st.data_editor(
            sbase,
            hide_index=True,
            use_container_width=True,
            column_config={
                "name": st.column_config.TextColumn("Leverantör"),
                "email": st.column_config.TextColumn("Mail vid beställning"),
                "website": st.column_config.TextColumn("Hemsida"),
                "username": st.column_config.TextColumn("Användarnamn"),
                "password": st.column_config.TextColumn("Lösenord"),
                "Ta bort": st.column_config.CheckboxColumn("Ta bort"),
            },
            key="sup_editor",
        )
        if st.button("Spara leverantörer", type="primary"):
            try:
                n = 0
                for sid in sedit.index:
                    new, old = sedit.loc[sid], sbase.loc[sid]
                    if new.equals(old):
                        continue
                    if bool(new["Ta bort"]):
                        supabase.table("suppliers").delete().eq("id", py(sid)).execute()
                    else:
                        supabase.table("suppliers").update({
                            "name": str(new["name"]).strip(),
                            "email": clean(new["email"]),
                            "website": clean(new["website"]),
                            "username": clean(new["username"]),
                            "password": clean(new["password"]),
                        }).eq("id", py(sid)).execute()
                    n += 1
                st.success(f"{n} leverantör(er) uppdaterade.")
                if n:
                    st.rerun()
            except Exception as e:
                msg = str(getattr(e, "message", e))
                if "foreign key" in msg.lower() or getattr(e, "code", "") == "23503":
                    st.error("Leverantören har produkter kopplade till sig. "
                             "Byt först leverantör på de produkterna under fliken Produkter.")
                else:
                    show_error("spara leverantörer", e)

    st.divider()
    with st.form("new_supplier", clear_on_submit=True):
        sname = st.text_input("Ny leverantör")
        smail = st.text_input("Mail vid beställning (valfritt)")
        sweb = st.text_input("Hemsida (valfritt)")
        suser = st.text_input("Användarnamn (valfritt)")
        spass = st.text_input("Lösenord (valfritt)")
        if st.form_submit_button("Lägg till leverantör"):
            if not sname.strip():
                st.warning("Namn måste fyllas i.")
            else:
                try:
                    supabase.table("suppliers").insert({
                        "name": sname.strip(),
                        "email": clean(smail),
                        "website": clean(sweb),
                        "username": clean(suser),
                        "password": clean(spass),
                    }).execute()
                    st.success(f"{sname} tillagd.")
                    st.rerun()
                except Exception as e:
                    show_error("lägga till leverantör", e)

with tab4:
    st.subheader("Inventering")

    msg = st.session_state.pop("inv_msg", None)
    if msg:
        changed, same, alerts = msg
        st.success(f"Inventeringen är sparad: {changed} ändrade, {same} stämde med systemet.")
        if alerts:
            st.warning("Under beställningspunkten, mail skickas till:\n\n"
                       + "\n".join(f"- {a}" for a in alerts))

    if products.empty:
        st.info("Inga produkter att inventera.")
    else:
        i1, i2 = st.columns(2)
        choice = i1.selectbox("Leverantör", ["Alla"] + list(id_to_name.values()),
                              key="inv_sup")
        by = i2.text_input("Inventerad av", key="inv_by", placeholder="Namn")

        if choice == "Alla":
            plist = products.sort_values(["Leverantör", "article_number"])
        else:
            plist = products[products["Leverantör"] == choice].sort_values("article_number")

        ver = st.session_state.get("inv_ver", 0)
        n_rows = len(plist)
        inv = pd.DataFrame(
            {
                "Artikelnummer": plist["article_number"].values,
                "Produkt": plist["name"].values,
                "Leverantör": plist["Leverantör"].values,
                "Systemsaldo": plist["stock_quantity"].values,
                "Räknat antal": [float("nan")] * n_rows,
                "Anmärkning": [""] * n_rows,
            },
            index=plist["id"].values,
        )
        st.caption("Fyll i Räknat antal för de produkter du har räknat. Tomma rader ändras inte.")
        ed = st.data_editor(
            inv,
            hide_index=True,
            use_container_width=True,
            disabled=["Artikelnummer", "Produkt", "Leverantör", "Systemsaldo"],
            column_config={
                "Räknat antal": st.column_config.NumberColumn(min_value=0, step=1),
                "Anmärkning": st.column_config.TextColumn(),
            },
            key=f"inv_{choice}_{ver}",
        )

        if st.button("💾 Spara inventering", type="primary", key="save_inv"):
            try:
                changed, same, alerts = 0, 0, []
                for pid in ed.index:
                    cnt = ed.loc[pid, "Räknat antal"]
                    if pd.isna(cnt):
                        continue
                    cnt = int(cnt)
                    row = products[products["id"] == pid].iloc[0]
                    old = int(row["stock_quantity"])
                    if cnt == old:
                        same += 1
                        continue
                    key = py(pid)
                    supabase.table("products").update(
                        {"stock_quantity": cnt, "updated_at": now()}
                    ).eq("id", key).execute()
                    note = clean(ed.loc[pid, "Anmärkning"]) or ""
                    who = clean(by) or "Inventering"
                    supabase.table("stock_history").insert({
                        "product_id": key,
                        "previous_quantity": old,
                        "new_quantity": cnt,
                        "change_quantity": cnt - old,
                        "reason": "Inventering",
                        "comment": f"{who}: {note}" if note else who,
                    }).execute()
                    changed += 1
                    rp_ = int(row["reorder_point"])
                    if cnt <= rp_ and old > rp_ and not row["is_ordered"]:
                        to = row["Mailas till"] or "ingen mottagare inställd"
                        alerts.append(f"{row['article_number']} {row['name']} → {to}")
                st.session_state["inv_ver"] = ver + 1
                st.session_state["inv_msg"] = (changed, same, alerts)
                st.rerun()
            except Exception as e:
                show_error("spara inventering", e)

        with st.expander("🖨️ Skriv ut som PDF (för papper)"):
            def make_pdf(df):
                buf = io.BytesIO()
                doc = SimpleDocTemplate(buf, pagesize=A4, leftMargin=12*mm, rightMargin=12*mm,
                                        topMargin=12*mm, bottomMargin=12*mm)
                styles = getSampleStyleSheet()
                story = [
                    Paragraph("Inventeringslista", styles["Title"]),
                    Paragraph(f"Utskriven {datetime.now(ZoneInfo('Europe/Stockholm')).strftime('%Y-%m-%d %H:%M')}   "
                              "Inventerad av: ____________________", styles["Normal"]),
                    Spacer(1, 6*mm),
                ]
                data = [["Art.nr", "Produkt", "Leverantör", "Systemsaldo",
                         "Räknat antal", "Anmärkning"]]
                for _, r in df.iterrows():
                    sup_name = r["Leverantör"] if r["Leverantör"] != NONE else "–"
                    data.append([
                        str(r["article_number"]),
                        Paragraph(str(r["name"]), styles["BodyText"]),
                        Paragraph(str(sup_name), styles["BodyText"]),
                        str(int(r["stock_quantity"])),
                        "",
                        "",
                    ])
                t = Table(
                    data,
                    colWidths=[24*mm, 48*mm, 32*mm, 24*mm, 28*mm, 30*mm],
                    rowHeights=[8*mm] + [10*mm] * (len(data) - 1),
                    repeatRows=1,
                )
                t.setStyle(TableStyle([
                    ("GRID", (0, 0), (-1, -1), 0.5, colors.black),
                    ("BACKGROUND", (0, 0), (-1, 0), TEAL),
                    ("TEXTCOLOR", (0, 0), (-1, 0), TEAL_DARK),
                    ("FONTNAME", (0, 0), (-1, 0), "Helvetica-Bold"),
                    ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, TEAL_LIGHT]),
                    ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
                    ("FONTSIZE", (0, 0), (-1, -1), 9),
                ]))
                story.append(t)
                doc.build(story)
                return buf.getvalue()

            st.download_button(
                "⬇️ Ladda ner inventeringslista (PDF)",
                data=make_pdf(plist),
                file_name=f"inventering_{datetime.now().strftime('%Y-%m-%d')}.pdf",
                mime="application/pdf",
            )

with tab5:
    st.subheader("Reservadress för beställningsmail")
    st.caption("Används när varken produkten eller leverantören har någon egen adress.")
    email = st.text_input("Global mailadress", value=global_email or "",
                          placeholder="namn@foretag.se")
    if st.button("Spara mailadress"):
        try:
            supabase.table("app_settings").upsert({"key": "alert_email", "value": email}).execute()
            st.success("Mailadressen är sparad.")
            st.rerun()
        except Exception as e:
            show_error("spara mailadress", e)    

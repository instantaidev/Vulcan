"""SAP mapping with recorded sandbox-shaped responses (no network)."""

from datetime import date

import pytest
from fastapi import HTTPException

from app.planning import sap_source

# Shape recorded from the sandbox on 2026-10-20 (A_SalesOrderItem with to_ScheduleLine and to_SalesOrder expanded)
ITEMS = [
    {"SalesOrder": "1", "SalesOrderItem": "10", "SalesOrderItemText": "Trad.Good 11,PD,Reg.Trading", "Material": "TG11",
     "RequestedQuantity": "3", "RequestedQuantityUnit": "PC", "TransactionCurrency": "USD", "NetAmount": "52.65",
     "DeliveryStatus": "C",
     "to_SalesOrder": {"OrganizationDivision": "00", "SoldToParty": "17100001", "CreationDate": "/Date(1471392000000)/"},
     "to_ScheduleLine": {"results": [{"ScheduleLine": "1", "RequestedDeliveryDate": "/Date(1471392000000)/",
                                      "ConfirmedDeliveryDate": None, "ScheduleLineOrderQuantity": "3",
                                      "DeliveredQtyInOrderQtyUnit": "3"}]}},
    {"SalesOrder": "2", "SalesOrderItem": "20", "SalesOrderItemText": "Two shipments", "Material": "TG12",
     "RequestedQuantity": "10", "RequestedQuantityUnit": "EA", "TransactionCurrency": "EUR", "NetAmount": "1000.00",
     "DeliveryStatus": "A",
     "to_SalesOrder": {"OrganizationDivision": "99", "SoldToParty": "17100002", "CreationDate": "/Date(1471392000000)/"},
     "to_ScheduleLine": {"results": [
         {"ScheduleLine": "1", "RequestedDeliveryDate": "/Date(1471392000000)/", "ScheduleLineOrderQuantity": "4"},
         {"ScheduleLine": "2", "RequestedDeliveryDate": None, "ConfirmedDeliveryDate": "/Date(1473984000000)/",
          "ScheduleLineOrderQuantity": "6"}]}},
    {"SalesOrder": "3", "SalesOrderItem": "30", "Material": "X", "RequestedQuantity": "1", "NetAmount": "5",
     "to_SalesOrder": {"SoldToParty": "17100003"}, "to_ScheduleLine": {"results": []}},  # no date anywhere: skipped
]


@pytest.fixture(autouse=True)
def fresh():
    sap_source.clear_cache()
    yield
    sap_source.clear_cache()


def test_mapping_one_line_per_schedule_line():
    lines = sap_source.map_lines(ITEMS, None)
    assert [l.line_id for l in lines] == ["1/10/1", "2/20/1", "2/20/2"]
    first = lines[0]
    assert (first.customer_id, first.customer_name, first.division, first.material, first.product) == (
        "17100001", "17100001", "MMP", "TG11", "Trad.Good 11,PD,Reg.Trading")
    assert (first.qty, first.unit, first.currency, first.sap_status) == (3, "PC", "USD", "C")
    assert first.unit_price == 17.55 and first.value == 52.65
    assert first.customer_delivery_date == date(2016, 8, 17) and first.dispatch_date is None
    assert first.design_no is None and first.repeat is None


def test_customer_po_comes_from_the_order_header_and_is_null_when_missing():
    with_po = [{**ITEMS[0], "to_SalesOrder": {**ITEMS[0]["to_SalesOrder"], "PurchaseOrderByCustomer": "PO-45872 "}}]
    assert sap_source.map_lines(with_po, None)[0].customer_po == "PO-45872"
    assert sap_source.map_lines(ITEMS, None)[0].customer_po is None  # the sandbox has none
    blank = [{**ITEMS[0], "to_SalesOrder": {**ITEMS[0]["to_SalesOrder"], "PurchaseOrderByCustomer": "  "}}]
    assert sap_source.map_lines(blank, None)[0].customer_po is None


def test_unmapped_division_shows_the_raw_code_and_amounts_stay_in_their_currency():
    second, third = sap_source.map_lines(ITEMS, None)[1:]
    assert second.division == "99" and second.currency == "EUR"
    assert (second.qty, third.qty) == (4, 6) and second.value == 400 and third.value == 600  # split by schedule qty
    assert third.customer_delivery_date == date(2016, 9, 16)  # ConfirmedDeliveryDate when no requested date


def test_dispatch_dates_from_deliveries():
    lines = sap_source.map_lines(ITEMS, {("1", "10"): date(2016, 8, 20)})
    assert lines[0].dispatch_date == date(2016, 8, 20) and lines[1].dispatch_date is None


def fake_odata(calls, delivery=None):
    def odata(service, entity, *, top, select, orderby=None, odata_filter=None, expand=None):
        calls.append((service, entity, expand))
        if service == sap_source.SALES_SERVICE:
            return ITEMS
        if delivery is None:
            raise HTTPException(502, "SAP error (403): forbidden")
        return delivery
    return odata


def test_load_without_the_delivery_service(monkeypatch):
    calls = []
    monkeypatch.setattr(sap_source, "odata_get", fake_odata(calls))
    lines, unavailable, fetched = sap_source.load()
    assert len(lines) == 3 and set(unavailable) == {"designNo", "repeat", "dispatchDate"}
    assert calls[0] == (sap_source.SALES_SERVICE, "A_SalesOrderItem", "to_ScheduleLine,to_SalesOrder")
    assert len(calls) == 2 and fetched.tzinfo is not None  # at most 3 calls


def test_load_with_the_delivery_service(monkeypatch):
    rows = [{"ReferenceSDDocument": "1", "ReferenceSDDocumentItem": "10", "ActualGoodsMovementDate": "/Date(1471824000000)/"},
            {"ReferenceSDDocument": "1", "ReferenceSDDocumentItem": "10", "ActualGoodsMovementDate": "/Date(1471996800000)/"}]
    monkeypatch.setattr(sap_source, "odata_get", fake_odata([], rows))
    lines, unavailable, _ = sap_source.load()
    assert unavailable == ("designNo", "repeat") and lines[0].dispatch_date == date(2016, 8, 24)  # the latest goods issue


def test_cached_for_sixty_seconds(monkeypatch):
    calls = []
    monkeypatch.setattr(sap_source, "odata_get", fake_odata(calls))
    first = sap_source.load()
    n = len(calls)
    assert sap_source.load()[2] == first[2] and len(calls) == n
    sap_source.clear_cache()
    sap_source.load()
    assert len(calls) == 2 * n


def test_sap_errors_propagate_as_readable_502(monkeypatch):
    def boom(*a, **k):
        raise HTTPException(502, "SAP rejected the API key (401). Check SAP_API_KEY in backend/.env.")
    monkeypatch.setattr(sap_source, "odata_get", boom)
    with pytest.raises(HTTPException) as e:
        sap_source.load()
    assert e.value.status_code == 502 and "SAP_API_KEY" in e.value.detail

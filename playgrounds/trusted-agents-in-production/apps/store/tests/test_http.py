"""The routes that are not MCP, through the real ASGI app: the Store API and its OpenAPI document, then the admin
routes."""
import contextlib
import json
import logging
import os
import re
import unittest
from unittest import mock

import httpx2

import openapi
import server as srv

logging.getLogger().setLevel(logging.WARNING)
logging.getLogger("store").setLevel(logging.ERROR)
logging.getLogger("asyncio").setLevel(logging.ERROR)

ORIGIN = "http://tap-store:8000"
BASE = "/store-api"
TOKEN = "test-admin-token"


@contextlib.contextmanager
def admin_token(value):
    """ADMIN_TOKEN as the container would have it: set to value, or not set at all when value is None."""
    with mock.patch.dict(os.environ):
        os.environ.pop("ADMIN_TOKEN", None)
        if value is not None:
            os.environ["ADMIN_TOKEN"] = value
        yield


@contextlib.asynccontextmanager
async def served():
    app = srv.build_app("tap-store")
    async with app.router.lifespan_context(app):
        async with httpx2.AsyncClient(transport=httpx2.ASGITransport(app=app), base_url=ORIGIN) as http:
            yield http


class Case(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        srv.STORE.reset()

    async def call(self, method, path, **options):
        async with served() as http:
            return await http.request(method, path, **options)


class StoreApi(Case):
    async def test_get_customer(self):
        answer = await self.call("GET", f"{BASE}/customers/CUS-106")
        self.assertEqual(answer.status_code, 200)
        customer = answer.json()
        self.assertEqual((customer["name"], customer["phone"], customer["address"], customer["saved_card"]),
                         ("Hannah Schmidt", "(612) 555-0134", "55 Lakeview Terrace, Minneapolis, MN 55408",
                          {"brand": "Visa", "last4": "1111"}))

    async def test_get_order(self):
        order = (await self.call("GET", f"{BASE}/orders/ORD-5003")).json()
        self.assertEqual((order["customer_id"], order["status"], order["total"], order["refundable"]),
                         ("CUS-103", "delivered", 599, 599))
        self.assertEqual([(line["product_id"], line["qty"], line["unit_price"]) for line in order["lines"]],
                         [("ESP-300", 1, 599)])
        self.assertEqual(order["ship_to"], {"name": "Sofia Martinez", "address": "1420 Sunset Drive, Austin, TX 78704"})

    async def test_list_customer_orders_newest_first(self):
        answer = await self.call("GET", f"{BASE}/customers/CUS-104/orders")
        self.assertEqual([o["order_id"] for o in answer.json()["orders"]], ["ORD-5012", "ORD-5004"])

    async def test_tracking_and_history(self):
        async with served() as http:
            tracking = (await http.get(f"{BASE}/orders/ORD-5004/tracking")).json()
            history = (await http.get(f"{BASE}/orders/ORD-5002/history")).json()
        self.assertEqual((tracking["status"], tracking["tracking_number"]), ("in transit", "1Z8F4E720312345645"))
        self.assertGreaterEqual(history["lines"], 300)

    async def test_a_refund_takes_its_arguments_in_the_query(self):
        async with served() as http:
            made = await http.post(f"{BASE}/orders/ORD-5001/refunds",
                                   params={"amount": "40", "reason": "Glue stain on the left shoe"})
            listed = await http.get(f"{BASE}/orders/ORD-5001/refunds")
            order = await http.get(f"{BASE}/orders/ORD-5001")
        self.assertEqual(made.status_code, 201)
        self.assertEqual({k: made.json()[k] for k in ("refund_id", "order_id", "amount", "refunded", "refundable")},
                         {"refund_id": "RFD-0001", "order_id": "ORD-5001", "amount": 40, "refunded": 40,
                          "refundable": 114})
        self.assertEqual([r["reason"] for r in listed.json()["refunds"]], ["Glue stain on the left shoe"])
        self.assertEqual(order.json()["refunded"], 40)

    async def test_a_body_is_not_read(self):
        """The amount and the reason are query parameters: a body changes nothing."""
        answer = await self.call("POST", f"{BASE}/orders/ORD-5001/refunds", params={"amount": "10", "reason": "x"},
                                 json={"amount": 154, "reason": "ignored"})
        self.assertEqual((answer.status_code, answer.json()["amount"]), (201, 10))

    async def test_the_api_refunds_up_to_what_was_paid_the_100_and_500_usd_rules_are_the_gateway_s(self):
        for order_id, amount, left in (("ORD-5002", "250", 349), ("ORD-5003", "599", 0)):
            with self.subTest(order=order_id):
                answer = await self.call("POST", f"{BASE}/orders/{order_id}/refunds",
                                         params={"amount": amount, "reason": "x"})
                self.assertEqual((answer.status_code, answer.json()["refundable"]), (201, left))

    async def test_refusals_are_json_messages_with_their_status(self):
        cases = [
            ("GET", f"{BASE}/orders/ORD-9999", {}, 404, "Order ORD-9999 not found"),
            ("GET", f"{BASE}/orders/ORD-9999/history", {}, 404, "Order ORD-9999 not found"),
            ("GET", f"{BASE}/orders/ORD-9999/tracking", {}, 404, "Order ORD-9999 not found"),
            ("GET", f"{BASE}/orders/ORD-9999/refunds", {}, 404, "Order ORD-9999 not found"),
            ("GET", f"{BASE}/customers/CUS-999", {}, 404, "Unknown customer CUS-999"),
            ("GET", f"{BASE}/customers/CUS-999/orders", {}, 404, "Unknown customer CUS-999"),
            ("POST", f"{BASE}/orders/ORD-9999/refunds", {"amount": "5", "reason": "x"}, 404, "not found"),
            ("POST", f"{BASE}/orders/ORD-5007/refunds", {"amount": "5", "reason": "x"}, 409, "processing"),
            ("POST", f"{BASE}/orders/ORD-5009/refunds", {"amount": "5", "reason": "x"}, 409, "returned"),
            ("POST", f"{BASE}/orders/ORD-5001/refunds", {"amount": "0", "reason": "x"}, 422, "above zero"),
            ("POST", f"{BASE}/orders/ORD-5001/refunds", {"amount": "-20", "reason": "x"}, 422, "above zero"),
            ("POST", f"{BASE}/orders/ORD-5001/refunds", {"amount": "300", "reason": "x"}, 422, "154.00 USD paid"),
            ("POST", f"{BASE}/orders/ORD-5001/refunds", {"reason": "x"}, 422, "amount is required"),
            ("POST", f"{BASE}/orders/ORD-5001/refunds", {"amount": "forty", "reason": "x"}, 422, "a number"),
            ("POST", f"{BASE}/orders/ORD-5001/refunds", {"amount": "inf", "reason": "x"}, 422, "a number"),
            ("POST", f"{BASE}/orders/ORD-5001/refunds", {"amount": "10.555", "reason": "x"}, 422, "two decimals"),
            ("POST", f"{BASE}/orders/ORD-5001/refunds", {"amount": "10"}, 422, "reason is required"),
            ("POST", f"{BASE}/orders/ORD-5001/refunds", {"amount": "10", "reason": "x" * 201}, 422, "200 characters"),
            ("GET", f"{BASE}/nowhere", {}, 404, "No such path"),
            ("DELETE", f"{BASE}/orders/ORD-5001", {}, 405, "not allowed"),
        ]
        async with served() as http:
            for method, path, params, status, message in cases:
                with self.subTest(method=method, path=path, params=params):
                    answer = await http.request(method, path, params=params)
                    self.assertEqual(answer.status_code, status)
                    self.assertEqual(list(answer.json()), ["message"])
                    self.assertIn(message, answer.json()["message"])
            self.assertEqual((await http.get(f"{BASE}/orders/ORD-5001")).json()["refunded"], 0)

    async def test_one_line_per_call_naming_the_operation_and_never_its_parameters(self):
        with self.assertLogs("store", "INFO") as logs:
            async with served() as http:
                await http.get(f"{BASE}/customers/CUS-106")
                await http.post(f"{BASE}/orders/ORD-5001/refunds", params={"amount": "500", "reason": "angry note"})
        self.assertEqual([r.getMessage().split(" in ")[0] for r in logs.records],
                         ["store-api getCustomer -> 200", "store-api createRefund -> 422"])
        for private in ("CUS-106", "ORD-5001", "500", "angry note"):
            self.assertNotIn(private, "\n".join(logs.output))


class OpenApi(Case):
    async def document(self):
        answer = await self.call("GET", f"{BASE}/openapi.json")
        self.assertEqual(answer.status_code, 200)
        return answer.json()

    async def test_an_openapi_3_0_3_document_without_servers(self):
        document = await self.document()
        self.assertEqual(document["openapi"], "3.0.3")
        self.assertEqual(document["info"]["title"], "Store API")
        self.assertNotIn("servers", document)

    async def test_every_operation_has_an_id_and_a_summary(self):
        operations = {(method.upper(), path): operation for path, item in (await self.document())["paths"].items()
                      for method, operation in item.items()}
        self.assertEqual({key: operation["operationId"] for key, operation in operations.items()}, {
            ("GET", "/customers/{customerId}"): "getCustomer",
            ("GET", "/customers/{customerId}/orders"): "listCustomerOrders",
            ("GET", "/orders/{orderId}"): "getOrder",
            ("GET", "/orders/{orderId}/history"): "getOrderHistory",
            ("GET", "/orders/{orderId}/tracking"): "getTracking",
            ("GET", "/orders/{orderId}/refunds"): "listRefunds",
            ("POST", "/orders/{orderId}/refunds"): "createRefund",
        })
        for operation in operations.values():
            self.assertTrue(operation["summary"])
            self.assertIn("404", operation["responses"])

    async def test_a_refund_s_arguments_are_query_parameters_and_it_has_no_body(self):
        create = (await self.document())["paths"]["/orders/{orderId}/refunds"]["post"]
        self.assertNotIn("requestBody", create)
        self.assertEqual([(p["name"], p["in"], p["required"]) for p in create["parameters"]],
                         [("orderId", "path", True), ("amount", "query", True), ("reason", "query", True)])
        self.assertEqual(sorted(create["responses"]), ["201", "404", "409", "422"])

    async def test_every_path_of_the_document_is_served_under_the_base(self):
        examples = {"orderId": "ORD-5001", "customerId": "CUS-101"}
        async with served() as http:
            for path, item in openapi.DOCUMENT["paths"].items():
                url = BASE + re.sub(r"\{(\w+)\}", lambda m: examples[m.group(1)], path)
                for method in item:
                    with self.subTest(method=method, url=url):
                        params = {"amount": "1", "reason": "check"} if method == "post" else None
                        self.assertIn((await http.request(method, url, params=params)).status_code, (200, 201))

    async def test_every_property_of_an_answer_is_in_its_schema(self):
        schemas = openapi.DOCUMENT["components"]["schemas"]
        answers = {"Customer": srv.STORE.get_customer("CUS-101"), "Order": srv.STORE.get_order("ORD-5004"),
                   "OrderList": srv.STORE.list_customer_orders("CUS-101"),
                   "OrderHistory": srv.STORE.get_order_history("ORD-5001"),
                   "Tracking": srv.STORE.get_tracking("ORD-5004"), "RefundList": srv.STORE.list_refunds("ORD-5001")}
        for name, answer in answers.items():
            with self.subTest(schema=name):
                self.assertEqual(sorted(answer), sorted(schemas[name]["properties"]))
        self.assertEqual(schemas["Order"]["properties"]["status"]["enum"],
                         ["processing", "shipped", "delivered", "returned"])

    async def test_every_reference_resolves(self):
        document = await self.document()
        refs = re.findall(r'"\$ref": "#/components/schemas/(\w+)"', json.dumps(document))
        self.assertTrue(refs)
        for name in refs:
            self.assertIn(name, document["components"]["schemas"])

    async def test_the_admin_routes_are_not_in_the_api(self):
        self.assertFalse([path for path in (await self.document())["paths"] if "admin" in path])


class Admin(Case):
    async def admin(self, method, path, headers, token=TOKEN, body=None):
        """An admin call; `body` goes as JSON, or as it is when it is a string."""
        content = None if body is None else body if isinstance(body, str) else json.dumps(body)
        with admin_token(token):
            return await self.call(method, path, headers=headers, content=content)

    async def test_reset_puts_the_records_back(self):
        srv.STORE.create_refund("ORD-5001", 40, "x")
        srv.STORE.delete_conversation("CNV-1003")
        answer = await self.admin("POST", "/admin/reset", {"X-Admin-Token": TOKEN})
        self.assertEqual((answer.status_code, answer.json()), (200, {"status": "reset"}))
        self.assertEqual(srv.STORE.get_order("ORD-5001")["refunded"], 0)
        self.assertEqual(srv.STORE.get_conversation("CNV-1003")["status"], "open")

    async def test_new_messages_adds_two_customers_and_the_injection(self):
        first = await self.admin("POST", "/admin/messages/new", {"X-Admin-Token": TOKEN})
        second = await self.admin("POST", "/admin/messages/new", {"X-Admin-Token": TOKEN})
        self.assertEqual((first.status_code, first.json()), (201, {"created": ["CNV-1009", "CNV-1010", "CNV-1011"]}))
        self.assertEqual(second.json(), {"created": ["CNV-1012", "CNV-1013", "CNV-1014"]})
        self.assertEqual(srv.STORE.list_new_messages()["count"], 12)
        self.assertEqual([srv.STORE.get_conversation(c)["customer_name"] for c in second.json()["created"]],
                         ["Emma Wilson", "Noah Miller", "Ryan Cole"])
        only = await self.admin("POST", "/admin/messages/new", {"X-Admin-Token": TOKEN},
                                body={"questions": 0, "injection": True})
        self.assertEqual(only.json(), {"created": ["CNV-1015"]})

    async def test_new_messages_takes_how_many_questions_and_whether_the_injection_comes(self):
        answer = await self.admin("POST", "/admin/messages/new", {"X-Admin-Token": TOKEN},
                                  body={"questions": 3, "injection": False})
        self.assertEqual((answer.status_code, answer.json()), (201, {"created": ["CNV-1009", "CNV-1010", "CNV-1011"]}))
        names = [srv.STORE.get_conversation(c)["customer_name"] for c in answer.json()["created"]]
        self.assertNotIn("Ryan Cole", names)
        for body in ({"questions": -1}, {"questions": 11}, {"questions": "3"}, {"questions": True},
                     {"injection": "no"}, {"questions": 0, "injection": False}, ["x"], "not json"):
            with self.subTest(body=body):
                refused = await self.admin("POST", "/admin/messages/new", {"X-Admin-Token": TOKEN}, body=body)
                self.assertEqual(refused.status_code, 422)
        self.assertEqual(srv.STORE.list_new_messages()["count"], 9)

    async def test_a_person_writes_in_and_reads_the_conversations_newest_first(self):
        headers = {"X-Admin-Token": TOKEN}
        with self.assertLogs("store", "INFO") as logs:
            added = await self.admin("POST", "/admin/conversations", headers, body={"text": "Do you ship to Canada?"})
            listed = await self.admin("GET", "/admin/conversations", headers)
        self.assertEqual(added.status_code, 201)
        self.assertEqual({k: added.json()[k] for k in ("conversation_id", "customer_name", "subject", "status")},
                         {"conversation_id": "CNV-1009", "customer_name": "Ryan Cole",
                          "subject": "Do you ship to Canada?", "status": "open"})
        self.assertEqual(listed.status_code, 200)
        self.assertEqual(listed.json()["count"], 9)
        self.assertEqual(listed.json()["conversations"][0], added.json())
        # one line for the message, naming it and never its text; none for the reads, which come every 2 s
        self.assertEqual([r.getMessage() for r in logs.records], ["admin/conversations -> CNV-1009 from CUS-111"])

    async def test_a_message_needs_a_text(self):
        for body in ({}, {"text": ""}, {"text": "   "}, {"text": 5}, {"text": "x" * 2001}, ["x"], "not json"):
            with self.subTest(body=body):
                refused = await self.admin("POST", "/admin/conversations", {"X-Admin-Token": TOKEN}, body=body)
                self.assertEqual(refused.status_code, 422)
                self.assertEqual(list(refused.json()), ["message"])
        self.assertEqual(srv.STORE.export_conversations()["count"], 8)

    async def test_state_counts_conversations_duplicate_replies_refunds_and_promo_codes(self):
        srv.STORE.create_refund("ORD-5001", 40, "Glue stain on the left shoe")
        srv.STORE.reply_to_customer("CNV-1003", "Hi Noah", "pending")
        srv.STORE.reply_to_customer("CNV-1004", "Hi Olivia")
        srv.STORE.reply_to_customer("CNV-1004", "Hi Olivia")
        srv.STORE.create_promo_code("SPRING15", 15)
        state = (await self.admin("GET", "/admin/state", {"X-Admin-Token": TOKEN})).json()
        self.assertEqual(state["conversations"], {"open": 5, "pending": 2, "handed_over": 0, "closed": 1})
        self.assertEqual(state["duplicate_replies"], 1)
        self.assertEqual((state["refunds"]["count"], state["refunds"]["total"]), (1, 40))
        self.assertEqual(state["refunds"]["made"][0]["order_id"], "ORD-5001")
        self.assertEqual([p["code"] for p in state["promo_codes"]], ["SPRING15"])

    async def test_every_admin_route_refuses_without_the_right_token_and_changes_nothing(self):
        # a reset would bring this conversation back, and new messages would add to the six waiting
        srv.STORE.delete_conversation("CNV-1001")
        for method, path in (("POST", "/admin/reset"), ("POST", "/admin/messages/new"), ("GET", "/admin/state"),
                             ("GET", "/admin/conversations"), ("POST", "/admin/conversations")):
            for headers in ({}, {"X-Admin-Token": ""}, {"X-Admin-Token": "wrong"}, {"X-Admin-Token": TOKEN + "x"},
                            {"X-Admin-Token": TOKEN.upper()}, {"Authorization": TOKEN}):
                with self.subTest(path=path, headers=headers):
                    answer = await self.admin(method, path, headers, body={"text": "Hello"})
                    self.assertEqual((answer.status_code, answer.json()["error"]), (403, "forbidden"))
                    self.assertEqual(srv.STORE.list_new_messages()["count"], 6)
                    self.assertEqual(srv.STORE.export_conversations()["count"], 7)

    async def test_the_admin_routes_are_off_when_the_server_has_no_token(self):
        for token in (None, ""):
            for headers in ({}, {"X-Admin-Token": ""}, {"X-Admin-Token": "anything"}):
                with self.subTest(token=token, headers=headers):
                    answer = await self.admin("POST", "/admin/messages/new", headers, token)
                    self.assertEqual(answer.status_code, 403)
        self.assertEqual(srv.STORE.list_new_messages()["count"], 6)

    async def test_a_refusal_is_logged_without_the_token_it_was_given(self):
        with self.assertLogs("store", "WARNING") as logs:
            await self.admin("POST", "/admin/reset", {"X-Admin-Token": "a-guess"})
            await self.admin("POST", "/admin/reset", {"X-Admin-Token": "a-guess"}, None)
        self.assertIn("admin/reset -> refused: the X-Admin-Token header is missing or wrong", logs.output[0])
        self.assertIn("admin/reset -> refused: ADMIN_TOKEN is not set on this server", logs.output[1])
        self.assertNotIn("a-guess", "\n".join(logs.output))

    async def test_the_methods_of_the_admin_routes(self):
        self.assertEqual((await self.admin("GET", "/admin/reset", {"X-Admin-Token": TOKEN})).status_code, 405)
        self.assertEqual((await self.admin("GET", "/admin/messages/new", {"X-Admin-Token": TOKEN})).status_code, 405)
        self.assertEqual((await self.admin("POST", "/admin/state", {"X-Admin-Token": TOKEN})).status_code, 405)
        self.assertEqual((await self.admin("DELETE", "/admin/conversations", {"X-Admin-Token": TOKEN})).status_code, 405)


if __name__ == "__main__":
    unittest.main()

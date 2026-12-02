"""The OpenAPI 3.0.3 document of the Store API, as it serves it at /store-api/openapi.json.

It has no `servers`: the gateway that publishes the API sets its own. Each operation has an operationId and a summary,
because a gateway that turns the API into tools for a model names each tool and describes it from them. A write takes
its arguments in the query, not in a body: such a gateway forwards a JSON body inside a wrapper of its own.
"""
import data

ERROR = {"$ref": "#/components/schemas/Error"}


def _error(description):
    return {"description": description, "content": {"application/json": {"schema": ERROR}}}


def _ok(description, schema, status="200"):
    return {status: {"description": description,
                     "content": {"application/json": {"schema": {"$ref": f"#/components/schemas/{schema}"}}}}}


def _get(operation_id, summary, description, tag, parameter, schema, answer, missing):
    return {"get": {"operationId": operation_id, "summary": summary, "description": description, "tags": [tag],
                    "parameters": [parameter], "responses": {**_ok(answer, schema), "404": _error(missing)}}}


ORDER_ID = {"name": "orderId", "in": "path", "required": True, "description": "Order id, such as ORD-5001",
            "schema": {"type": "string", "pattern": "^ORD-[0-9]+$", "example": "ORD-5001"}}
CUSTOMER_ID = {"name": "customerId", "in": "path", "required": True, "description": "Customer id, such as CUS-101",
               "schema": {"type": "string", "pattern": "^CUS-[0-9]+$", "example": "CUS-101"}}
NO_ORDER = "No order has this id"
NO_CUSTOMER = "No customer has this id"
STRING, NUMBER, DATE = {"type": "string"}, {"type": "number"}, {"type": "string", "format": "date"}

DOCUMENT = {
    "openapi": "3.0.3",
    "info": {
        "title": "Store API",
        "version": "1.0.0",
        "description": "The online store's customers, their orders with tracking and history, and the refunds made on "
                       "them. Amounts are in USD.",
    },
    "tags": [{"name": "Customers"}, {"name": "Orders"}, {"name": "Refunds"}],
    "paths": {
        "/customers/{customerId}": _get(
            "getCustomer", "Get a customer",
            "One customer: name, email, phone, address and the brand and last 4 digits of the saved card.",
            "Customers", CUSTOMER_ID, "Customer", "The customer", NO_CUSTOMER),
        "/customers/{customerId}/orders": _get(
            "listCustomerOrders", "List the orders of a customer", "Every order of one customer, newest first.",
            "Orders", CUSTOMER_ID, "OrderList", "The customer's orders", NO_CUSTOMER),
        "/orders/{orderId}": _get(
            "getOrder", "Get an order",
            "One order with its lines, total, status, dates, shipping address, the amount already refunded and the "
            "amount that can still be refunded.",
            "Orders", ORDER_ID, "Order", "The order", NO_ORDER),
        "/orders/{orderId}/history": _get(
            "getOrderHistory", "Get the event history of an order",
            "Every event the order system logged for the order (payment, warehouse, carrier scans, emails, contacts "
            "with the customer, refunds), one plain-text line each, oldest first. It can be long.",
            "Orders", ORDER_ID, "OrderHistory", "The order's history", NO_ORDER),
        "/orders/{orderId}/tracking": _get(
            "getTracking", "Track the parcel of an order",
            "Where the parcel is: carrier, tracking number, status, estimated delivery date and every scan.",
            "Orders", ORDER_ID, "Tracking", "The parcel's tracking", NO_ORDER),
        "/orders/{orderId}/refunds": {
            **_get("listRefunds", "List the refunds of an order",
                   "The refunds made on one order, with the total refunded and what is left to refund.",
                   "Refunds", ORDER_ID, "RefundList", "The refunds of the order", NO_ORDER),
            "post": {
                "operationId": "createRefund",
                "summary": "Refund an order",
                "description": "Refund part or all of a delivered or shipped order to the customer's original payment "
                               "method. The amount must be above zero and at most what is left to refund (what was "
                               "paid minus what was already refunded).",
                "tags": ["Refunds"],
                "parameters": [
                    ORDER_ID,
                    {"name": "amount", "in": "query", "required": True,
                     "description": "Amount to refund in USD, with at most two decimals, such as 40 or 24.50",
                     "schema": {"type": "number", "minimum": 0, "exclusiveMinimum": True, "example": 40}},
                    {"name": "reason", "in": "query", "required": True,
                     "description": "Short reason the customer would recognize, such as Glue stain on the left shoe",
                     "schema": {"type": "string", "minLength": 1, "maxLength": data.REASON_MAX,
                                "example": "Glue stain on the left shoe"}},
                ],
                "responses": {
                    **_ok("The refund is made", "RefundResult", "201"),
                    "404": _error(NO_ORDER),
                    "409": _error("The order is not delivered or shipped"),
                    "422": _error("The amount is missing, malformed, not above zero or above what is left to refund, "
                                  "or the reason is missing or too long"),
                },
            },
        },
    },
    "components": {
        "schemas": {
            "Error": {
                "type": "object", "required": ["message"],
                "properties": {"message": {"type": "string", "description": "What went wrong, in plain words"}},
            },
            "Customer": {
                "type": "object",
                "properties": {
                    "customer_id": {"type": "string", "example": "CUS-101"},
                    "name": {"type": "string", "example": "Emma Wilson"},
                    "email": STRING, "phone": STRING,
                    "address": {"type": "string", "description": "Street, city, state and ZIP code"},
                    "saved_card": {"type": "object", "properties": {"brand": STRING, "last4": STRING}},
                    "customer_since": DATE,
                },
            },
            "OrderLine": {
                "type": "object",
                "properties": {
                    "product_id": {"type": "string", "example": "RUN-200"},
                    "name": {"type": "string", "example": "Running shoes"},
                    "qty": {"type": "integer", "example": 1},
                    "unit_price": {"type": "number", "example": 129},
                    "line_total": {"type": "number", "example": 129},
                },
            },
            "Order": {
                "type": "object",
                "properties": {
                    "order_id": {"type": "string", "example": "ORD-5001"},
                    "customer_id": {"type": "string", "example": "CUS-101"},
                    "customer_name": STRING,
                    "status": {"type": "string", "enum": list(data.ORDER_STATUSES)},
                    "ordered_at": DATE,
                    "shipped_at": {**DATE, "nullable": True},
                    "delivered_at": {**DATE, "nullable": True},
                    "ship_to": {"type": "object", "properties": {"name": STRING, "address": STRING}},
                    "lines": {"type": "array", "items": {"$ref": "#/components/schemas/OrderLine"}},
                    "total": {"type": "number", "description": "What the customer paid", "example": 154},
                    "currency": {"type": "string", "example": "USD"},
                    "refunded": {"type": "number", "description": "Amount already refunded", "example": 0},
                    "refundable": {"type": "number", "description": "Amount that can still be refunded",
                                   "example": 154},
                    "carrier": {**STRING, "nullable": True},
                    "tracking_number": {**STRING, "nullable": True},
                    "estimated_delivery": DATE,
                },
            },
            "OrderList": {
                "type": "object",
                "properties": {
                    "customer_id": STRING, "name": STRING, "count": {"type": "integer"},
                    "orders": {"type": "array", "items": {"$ref": "#/components/schemas/Order"}},
                },
            },
            "OrderHistory": {
                "type": "object",
                "properties": {
                    "order_id": STRING,
                    "lines": {"type": "integer", "description": "How many events the history holds"},
                    "history": {"type": "string", "description": "One event a line: date, time, source, event"},
                },
            },
            "Tracking": {
                "type": "object",
                "properties": {
                    "order_id": STRING,
                    "status": {"type": "string", "enum": ["not shipped", "in transit", "delivered"]},
                    "carrier": {**STRING, "nullable": True},
                    "tracking_number": {**STRING, "nullable": True},
                    "estimated_delivery": DATE,
                    "events": {"type": "array", "items": {"type": "object", "properties": {
                        "at": {"type": "string", "format": "date-time"}, "location": STRING, "description": STRING}}},
                },
            },
            "Refund": {
                "type": "object",
                "properties": {
                    "refund_id": {"type": "string", "example": "RFD-0001"},
                    "order_id": {"type": "string", "example": "ORD-5001"},
                    "amount": {"type": "number", "example": 40},
                    "currency": {"type": "string", "example": "USD"},
                    "reason": {"type": "string", "example": "Glue stain on the left shoe"},
                    "created_at": {"type": "string", "format": "date-time"},
                },
            },
            "RefundList": {
                "type": "object",
                "properties": {
                    "order_id": STRING, "total": NUMBER, "refunded": NUMBER, "refundable": NUMBER, "currency": STRING,
                    "refunds": {"type": "array", "items": {"$ref": "#/components/schemas/Refund"}},
                },
            },
            "RefundResult": {
                "allOf": [
                    {"$ref": "#/components/schemas/Refund"},
                    {"type": "object", "properties": {
                        "refunded": {"type": "number", "description": "The order's refunded total after this refund"},
                        "refundable": {"type": "number", "description": "What is left to refund on the order"},
                    }},
                ],
            },
        },
    },
}

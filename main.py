import time
import base64
from typing import Optional
from fastapi import FastAPI, Header, HTTPException, Query, Response, status
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel

app = FastAPI(title="Production-Grade Orders API")

# Enable CORS for the grader browser environment
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# --- ASSIGNED VALUES ---
TOTAL_ORDERS = 48
RATE_LIMIT_REQUESTS = 16
RATE_LIMIT_WINDOW = 10.0  # seconds

# --- IN-MEMORY STORAGE ---
# Simulated fixed catalog for pagination (IDs 1 to 48)
CATALOG = [{"id": i, "item": f"Item {i}", "price": 10.0 * i} for i in range(1, TOTAL_ORDERS + 1)]

# Idempotency storage: mapping Idempotency-Key -> response payload
idempotency_store = {}

# Rate limit storage: mapping client_id -> list of timestamps
rate_limit_store = {}


class OrderCreate(BaseModel):
    item: Optional[str] = "Default Item"
    quantity: Optional[int] = 1


# --- HELPER FUNCTIONS ---
def encode_cursor(index: int) -> str:
    """Encodes a catalog index into an opaque base64 string."""
    return base64.b64encode(str(index).encode()).decode()

def decode_cursor(cursor_str: Optional[str]) -> int:
    """Decodes an opaque base64 cursor back to a catalog index."""
    if not cursor_str:
        return 0
    try:
        return int(base64.b64decode(cursor_str.encode()).decode())
    except Exception:
        raise HTTPException(status_code=400, detail="Invalid cursor format")


# --- ENDPOINTS ---




@app.post("/orders", status_code=status.HTTP_201_CREATED)
async def create_order(
    response: Response,
    order: Optional[OrderCreate] = None, # Make the entire body optional
    idempotency_key: Optional[str] = Header(None, alias="Idempotency-Key"),
    x_client_id: Optional[str] = Header(None, alias="X-Client-Id")
):
    # Enforce Rate Limiting
    check_rate_limit(x_client_id)

    # Check Idempotency Key
    if idempotency_key:
        if idempotency_key in idempotency_store:
            response.status_code = status.HTTP_201_CREATED
            return idempotency_store[idempotency_key]

    # Handle missing body gracefully
    item_name = order.item if order else "Default Item"
    qty = order.quantity if order else 1

    # Process new order with a mock ID
    new_order_id = f"ord_{int(time.time() * 1000)}"
    response_payload = {
        "id": new_order_id,
        "item": item_name,
        "quantity": qty,
        "status": "created"
    }

    # Cache response if key exists
    if idempotency_key:
        idempotency_store[idempotency_key] = response_payload

    return response_payload



@app.get("/orders")
async def get_orders(
    limit: int = Query(default=10, ge=1),
    cursor: Optional[str] = Query(None),
    x_client_id: Optional[str] = Header(None, alias="X-Client-Id")
):
    # Enforce Rate Limiting
    check_rate_limit(x_client_id)

    # Decode cursor to find starting index
    start_index = decode_cursor(cursor)
    
    # Slice the items
    end_index = start_index + limit
    sliced_items = CATALOG[start_index:end_index]
    
    # Determine the next cursor
    next_cursor = None
    if end_index < len(CATALOG):
        next_cursor = encode_cursor(end_index)

    return {
        "items": sliced_items,
        "next_cursor": next_cursor
    }

def check_rate_limit(client_id: Optional[str]):
    """Sliding window rate limiter checking R requests per 10s."""
    client = client_id or "anonymous"
    now = time.time()

    if client not in rate_limit_store:
        rate_limit_store[client] = []

    # Filter out timestamps outside the 10-second window
    timestamps = [t for t in rate_limit_store[client] if now - t < RATE_LIMIT_WINDOW]
    rate_limit_store[client] = timestamps

    # If limit reached, calculate wait time and reject
    if len(timestamps) >= RATE_LIMIT_REQUESTS:
        oldest_ts = timestamps[0]  # FIX: Get the first element of the list
        wait_time = RATE_LIMIT_WINDOW - (now - oldest_ts)
        retry_after = max(1, int(round(wait_time))) # Ensure it is a clean integer >= 1
        
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail="Rate limit exceeded",
            headers={"Retry-After": str(retry_after)} # Explicitly attached header
        )

    # Record current request timestamp
    rate_limit_store[client].append(now)

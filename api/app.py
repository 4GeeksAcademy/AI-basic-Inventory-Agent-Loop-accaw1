import csv
import logging
import os
import tempfile
from pathlib import Path
from threading import RLock

from fastapi import FastAPI, HTTPException, Query, status
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator

DATA_FILE = Path(os.getenv("INVENTORY_FILE", Path(__file__).resolve().parent.parent / "products.csv"))
FIELDS = ("id", "name", "quantity", "unit", "location")
lock = RLock()
app = FastAPI(title="Coffee Shop Inventory")
logger = logging.getLogger(__name__)


class StorageError(Exception):
    pass


@app.exception_handler(StorageError)
def storage_error_handler(_request, exc: StorageError) -> JSONResponse:
    logger.error("Inventory storage error: %s", exc)
    return JSONResponse(status_code=500, content={"detail": "Inventory storage could not be read or written"})


class ProductCreate(BaseModel):
    model_config = ConfigDict(allow_inf_nan=False)

    name: str = Field(min_length=1)
    quantity: float = Field(ge=0)
    unit: str = Field(min_length=1)
    location: str = Field(default="Main", min_length=1)

    @field_validator("name", "unit", "location")
    @classmethod
    def strip_text(cls, value: str) -> str:
        value = value.strip()
        if not value:
            raise ValueError("Must not be blank")
        return value


class Product(ProductCreate):
    id: int


class StockChange(BaseModel):
    model_config = ConfigDict(allow_inf_nan=False)

    delta: float


def read_products() -> list[Product]:
    try:
        if not DATA_FILE.exists():
            return []
        with DATA_FILE.open(newline="", encoding="utf-8") as file:
            reader = csv.DictReader(file)
            if reader.fieldnames != list(FIELDS):
                raise ValueError("Invalid inventory CSV header")
            return [Product.model_validate(row) for row in reader]
    except (OSError, UnicodeError, csv.Error, ValueError, ValidationError) as exc:
        raise StorageError(str(exc)) from exc


def write_products(products: list[Product]) -> None:
    temporary_path = None
    try:
        DATA_FILE.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile(
            mode="w", newline="", encoding="utf-8", dir=DATA_FILE.parent, delete=False
        ) as file:
            temporary_path = Path(file.name)
            writer = csv.DictWriter(file, fieldnames=FIELDS)
            writer.writeheader()
            writer.writerows(product.model_dump() for product in products)
            file.flush()
            os.fsync(file.fileno())
        os.replace(temporary_path, DATA_FILE)
    except (OSError, csv.Error) as exc:
        raise StorageError(str(exc)) from exc
    finally:
        if temporary_path is not None:
            temporary_path.unlink(missing_ok=True)


@app.get("/inventory", response_model=list[Product])
def list_inventory() -> list[Product]:
    with lock:
        return read_products()


@app.get("/inventory/alerts", response_model=list[Product])
def inventory_alerts(threshold: float = Query(default=10, ge=0, allow_inf_nan=False)) -> list[Product]:
    with lock:
        return [product for product in read_products() if product.quantity < threshold]


@app.post("/inventory", response_model=Product, status_code=status.HTTP_201_CREATED)
def add_product(data: ProductCreate) -> Product:
    with lock:
        products = read_products()
        if any(
            product.name.casefold() == data.name.casefold()
            and product.location.casefold() == data.location.casefold()
            for product in products
        ):
            raise HTTPException(status_code=409, detail="A product with this name already exists at this location")
        product = Product(id=max((item.id for item in products), default=0) + 1, **data.model_dump())
        products.append(product)
        write_products(products)
        return product


@app.patch("/inventory/{product_id}", response_model=Product)
def update_stock(product_id: int, change: StockChange) -> Product:
    with lock:
        products = read_products()
        for product in products:
            if product.id == product_id:
                quantity = product.quantity + change.delta
                if quantity < 0:
                    raise HTTPException(status_code=400, detail="Stock cannot become negative")
                try:
                    updated = Product.model_validate({**product.model_dump(), "quantity": quantity})
                except ValueError as exc:
                    raise HTTPException(status_code=400, detail="Resulting stock quantity is invalid") from exc
                products[products.index(product)] = updated
                write_products(products)
                return updated
        raise HTTPException(status_code=404, detail="Product not found")

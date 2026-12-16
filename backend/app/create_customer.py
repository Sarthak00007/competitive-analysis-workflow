"""Create a customer and print their API key once.

Usage: python -m app.create_customer "Customer A"
"""

import sys

from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.auth import generate_api_key, hash_api_key
from app.db import get_engine
from app.models import Base, Customer


def main() -> None:
    if len(sys.argv) != 2 or not sys.argv[1].strip():
        sys.exit('Usage: python -m app.create_customer "Customer name"')
    name = sys.argv[1].strip()

    Base.metadata.create_all(get_engine())
    api_key = generate_api_key()
    with Session(get_engine()) as db:
        db.add(Customer(name=name, api_key_hash=hash_api_key(api_key)))
        try:
            db.commit()
        except IntegrityError:
            sys.exit(f"Customer {name!r} already exists")

    print(f"Created {name}. Save this API key now; it cannot be shown again:")
    print(api_key)


if __name__ == "__main__":
    main()

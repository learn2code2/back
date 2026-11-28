"""Demo users for the demo login (no Auth0 account). Idempotent: `uv run python -m app.seed`."""

from sqlmodel import Session

from app.db import get_engine
from app.models import User

DEMO_USERS = [
    User(id="usr_demoteacher", name="Demo Teacher", role="teacher"),
    User(id="usr_demostudent1", name="Demo Student 1", role="student"),
    User(id="usr_demostudent2", name="Demo Student 2", role="student"),
]


def seed(session: Session) -> int:
    created = 0
    for user in DEMO_USERS:
        if session.get(User, user.id) is None:
            session.add(User.model_validate(user.model_dump()))
            created += 1
    session.commit()
    return created


if __name__ == "__main__":
    with Session(get_engine()) as session:
        print(f"demo users created: {seed(session)}")

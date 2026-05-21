from fastapi import APIRouter, Depends, status
from fastapi.responses import JSONResponse
from sqlalchemy.orm import Session
from jose import jwt
from datetime import datetime, timedelta, timezone
import os
from pydantic import BaseModel
from typing import Optional

from .models import User
from .database import get_db

router = APIRouter(prefix="/auth", tags=["auth"])

SECRET_KEY = os.getenv("SECRET_KEY", "super-secret-key-change-in-production")
ALGORITHM = os.getenv("JWT_ALGORITHM", "HS256")
ACCESS_TOKEN_EXPIRE_MINUTES = int(os.getenv("ACCESS_TOKEN_EXPIRE_MINUTES", "60"))


class RegisterRequest(BaseModel):
    username: str
    password: str
    email: Optional[str] = ""


class LoginRequest(BaseModel):
    username: str
    password: str


def create_access_token(identity: str) -> str:
    expire = datetime.now(timezone.utc) + timedelta(minutes=ACCESS_TOKEN_EXPIRE_MINUTES)
    payload = {"sub": identity, "exp": expire}
    return jwt.encode(payload, SECRET_KEY, algorithm=ALGORITHM)


def err(msg: str, status_code: int) -> JSONResponse:
    """Error response shape the frontend reads as err.response.data.error."""
    return JSONResponse(status_code=status_code, content={"error": msg})


@router.post("/register", status_code=status.HTTP_201_CREATED)
def register(data: RegisterRequest, db: Session = Depends(get_db)):
    if db.query(User).filter(User.username == data.username).first():
        return err("Username already exists", 400)
    user = User(username=data.username, email=data.email or "")
    user.set_password(data.password)
    db.add(user)
    db.commit()
    return {"message": "Registration successful"}


@router.post("/login")
def login(data: LoginRequest, db: Session = Depends(get_db)):
    user = db.query(User).filter(User.username == data.username).first()
    if not user or not user.check_password(data.password):
        return err("Login failed", 401)
    access_token = create_access_token(identity=user.username)
    return {"access_token": access_token, "token_type": "bearer"}


@router.post("/logout")
def logout():
    # JWT is stateless — nothing to invalidate server-side; the client just drops the token.
    return {"message": "Logout successful"}

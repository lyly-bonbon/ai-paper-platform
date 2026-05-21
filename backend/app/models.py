from sqlalchemy import Column, Integer, String, Text, DateTime, ForeignKey
from sqlalchemy.orm import relationship, declarative_base
from werkzeug.security import generate_password_hash, check_password_hash
from datetime import datetime

Base = declarative_base()


class User(Base):
    __tablename__ = "user"

    id = Column(Integer, primary_key=True, index=True)
    username = Column(String(50), unique=True, nullable=False, index=True)
    password_hash = Column(String(255), nullable=False)
    email = Column(String(100))

    histories = relationship("History", back_populates="user", lazy="select")

    def set_password(self, password: str):
        self.password_hash = generate_password_hash(password)

    def check_password(self, password: str) -> bool:
        return check_password_hash(self.password_hash, password)


class Paper(Base):
    __tablename__ = "papers"

    id = Column(String(50), primary_key=True, index=True)
    title = Column(String(500))
    authors = Column(Text)
    abstract = Column(Text)
    publish_time = Column(Text)
    pdf_link = Column(Text)
    year = Column(Integer)
    month = Column(Integer)
    like_num = Column(Integer, default=0)
    author_num = Column(String(100))
    github_num = Column(String(100))
    comment_num = Column(Integer, default=0)
    img_link = Column(Text)


class History(Base):
    __tablename__ = "history"

    id = Column(Integer, primary_key=True, index=True)
    user_id = Column(Integer, ForeignKey("user.id"), nullable=False)
    arxiv_id = Column(String(50), nullable=False)
    title = Column(String(500))
    like_num = Column(Integer, default=0)
    github_num = Column(String(100))
    img_link = Column(Text)
    access_time = Column(DateTime, default=datetime.utcnow)

    user = relationship("User", back_populates="histories")

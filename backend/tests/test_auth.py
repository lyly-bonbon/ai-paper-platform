import pytest


class TestRegister:
    def test_register_success(self, client):
        resp = client.post("/auth/register", json={
            "username": "newuser",
            "password": "password123",
            "email": "new@example.com",
        })
        assert resp.status_code == 201
        assert resp.json()["message"] == "Registration successful"

    def test_register_duplicate_username(self, client):
        payload = {"username": "dupuser", "password": "pass", "email": ""}
        client.post("/auth/register", json=payload)
        resp = client.post("/auth/register", json=payload)
        assert resp.status_code == 400
        assert "error" in resp.json()
        assert "already exists" in resp.json()["error"]

    def test_register_without_email(self, client):
        resp = client.post("/auth/register", json={
            "username": "noemailuser",
            "password": "pass123",
        })
        assert resp.status_code == 201


class TestLogin:
    def test_login_success(self, client, registered_user):
        resp = client.post("/auth/login", json={
            "username": registered_user["username"],
            "password": registered_user["password"],
        })
        assert resp.status_code == 200
        data = resp.json()
        assert "access_token" in data
        assert data["token_type"] == "bearer"

    def test_login_wrong_password(self, client, registered_user):
        resp = client.post("/auth/login", json={
            "username": registered_user["username"],
            "password": "wrongpassword",
        })
        assert resp.status_code == 401
        assert "error" in resp.json()
        assert "Login failed" in resp.json()["error"]

    def test_login_nonexistent_user(self, client):
        resp = client.post("/auth/login", json={
            "username": "ghost",
            "password": "nopass",
        })
        assert resp.status_code == 401
        assert "error" in resp.json()


class TestLogout:
    def test_logout(self, client):
        resp = client.post("/auth/logout")
        assert resp.status_code == 200
        assert resp.json()["message"] == "Logout successful"

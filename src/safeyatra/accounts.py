"""Optional, isolated SQLAlchemy account API for the statewide preview."""
from __future__ import annotations

import os
import secrets
from datetime import datetime, timezone

from flask import jsonify, request, session
from werkzeug.security import check_password_hash, generate_password_hash

try:
    from sqlalchemy import CheckConstraint, DateTime, ForeignKey, Integer, String, Text, create_engine, delete, func, select
    from sqlalchemy.exc import OperationalError, TimeoutError as PoolTimeout
    from sqlalchemy.engine import make_url
    from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship, sessionmaker
except ImportError:  # account APIs stay explicitly disabled without optional DB dependencies
    DeclarativeBase = None


def integrate_accounts(app, database_url: str | None = None):
    if DeclarativeBase is None:
        app.extensions["safeyatra_accounts"] = None
        return

    class Base(DeclarativeBase):
        pass

    class User(Base):
        __tablename__ = "users"
        id: Mapped[int] = mapped_column(Integer, primary_key=True)
        email: Mapped[str] = mapped_column(String(320), unique=True, nullable=False)
        password_hash: Mapped[str] = mapped_column(String(255), nullable=False)
        created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())
        saved_places: Mapped[list["SavedPlace"]] = relationship(cascade="all, delete-orphan")
        saved_routes: Mapped[list["SavedRoute"]] = relationship(cascade="all, delete-orphan")
        search_history: Mapped[list["SearchHistory"]] = relationship(cascade="all, delete-orphan")

    class SavedPlace(Base):
        __tablename__ = "saved_places"
        __table_args__ = (CheckConstraint("latitude >= -90 AND latitude <= 90"), CheckConstraint("longitude >= -180 AND longitude <= 180"))
        id: Mapped[int] = mapped_column(Integer, primary_key=True)
        user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
        label: Mapped[str] = mapped_column(String(240), nullable=False)
        latitude: Mapped[float] = mapped_column(nullable=False)
        longitude: Mapped[float] = mapped_column(nullable=False)
        created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())

    class SavedRoute(Base):
        __tablename__ = "saved_routes"
        id: Mapped[int] = mapped_column(Integer, primary_key=True)
        user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
        start_label: Mapped[str] = mapped_column(String(240), nullable=False)
        end_label: Mapped[str] = mapped_column(String(240), nullable=False)
        distance_m: Mapped[int] = mapped_column(Integer, nullable=False)
        route_geojson: Mapped[str] = mapped_column(Text, nullable=False)
        created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())

    class SearchHistory(Base):
        __tablename__ = "search_history"
        id: Mapped[int] = mapped_column(Integer, primary_key=True)
        user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
        query_text: Mapped[str] = mapped_column(String(240), nullable=False)
        created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())

    url = database_url or os.environ.get("DATABASE_URL")
    engine = None
    factory = None
    if url:
        if url.startswith("postgres://"):
            url = "postgresql+psycopg://" + url[len("postgres://"):]
        elif url.startswith("postgresql://"):
            url = "postgresql+psycopg://" + url[len("postgresql://"):]
        connect_args = {"sslmode": make_url(url).query.get("sslmode") if make_url(url).query.get("sslmode") in ("verify-ca", "verify-full") else "require",
                        "prepare_threshold": None, "connect_timeout": 10} if url.startswith("postgresql+") else {}
        engine = create_engine(url, pool_size=2, max_overflow=0, pool_timeout=10, pool_recycle=300,
                               hide_parameters=True, pool_pre_ping=True, connect_args=connect_args)
        factory = sessionmaker(engine, expire_on_commit=False)
    app.extensions["safeyatra_accounts"] = {"engine": engine, "factory": factory, "models": (Base, User, SavedPlace, SavedRoute, SearchHistory)}

    @app.errorhandler(OperationalError)
    @app.errorhandler(PoolTimeout)
    def connection_error(_error):
        return jsonify({"error": "Account storage is temporarily unavailable. Please retry."}), 503

    def account_session():
        if factory is None:
            return None
        db = factory()
        if engine.dialect.name == "postgresql" and session.get("user_id") is not None:
            db.execute(select(func.set_config("app.current_user_id", str(session["user_id"]), True)))
        return db

    def csrf_valid():
        token = session.get("csrf_token")
        return bool(token and secrets.compare_digest(token, request.headers.get("X-CSRF-Token", "")))

    def unavailable():
        return jsonify({"error": "Persistent account storage is not configured for this isolated application."}), 503

    def record_search(query: str, user_id: int):
        if factory is None: return
        with factory() as db:
            if engine.dialect.name == "postgresql":
                db.execute(select(func.set_config("app.current_user_id", str(user_id), True)))
            db.add(SearchHistory(user_id=user_id, query_text=str(query)[:240])); db.commit()

    @app.get("/api/auth/csrf")
    def auth_csrf():
        token = session.setdefault("csrf_token", secrets.token_urlsafe(32))
        return jsonify({"csrf_token": token})

    @app.post("/api/auth/register")
    def auth_register():
        if factory is None: return unavailable()
        if not csrf_valid(): return jsonify({"error": "CSRF token is missing or invalid."}), 403
        body = request.get_json(silent=True) or {}; email = str(body.get("email", "")).strip().lower(); password = str(body.get("password", ""))
        if len(email) > 320 or "@" not in email or len(password) < 12 or len(password) > 1024:
            return jsonify({"error": "Provide a valid email and a password of at least 12 characters."}), 400
        with account_session() as db:
            if db.scalar(select(User).where(User.email == email)):
                return jsonify({"error": "An account already exists for this email."}), 409
            user = User(email=email, password_hash=generate_password_hash(password, method="scrypt")); db.add(user); db.commit()
            session.clear(); session["user_id"] = user.id; session["csrf_token"] = secrets.token_urlsafe(32)
            return jsonify({"id": user.id, "email": user.email}), 201

    @app.post("/api/auth/login")
    def auth_login():
        if factory is None: return unavailable()
        if not csrf_valid(): return jsonify({"error": "CSRF token is missing or invalid."}), 403
        body = request.get_json(silent=True) or {}; email = str(body.get("email", "")).strip().lower()
        with account_session() as db:
            user = db.scalar(select(User).where(User.email == email))
            if not user or not check_password_hash(user.password_hash, str(body.get("password", ""))):
                return jsonify({"error": "Email or password is incorrect."}), 401
            session.clear(); session["user_id"] = user.id; session["csrf_token"] = secrets.token_urlsafe(32)
            return jsonify({"id": user.id, "email": user.email})

    @app.post("/api/auth/logout")
    def auth_logout():
        if not csrf_valid(): return jsonify({"error": "CSRF token is missing or invalid."}), 403
        session.clear(); return jsonify({"ok": True})

    @app.get("/api/auth/me")
    def auth_me():
        if factory is None: return unavailable()
        uid = session.get("user_id")
        if uid is None: return jsonify({"authenticated": False})
        with account_session() as db:
            user = db.get(User, uid)
            return jsonify({"authenticated": bool(user), "email": user.email if user else None})

    @app.route("/api/account/places", methods=["GET", "POST"])
    def account_places():
        if factory is None: return unavailable()
        uid = session.get("user_id")
        if uid is None: return jsonify({"error": "Sign in to access saved places."}), 401
        with account_session() as db:
            if request.method == "GET":
                return jsonify({"items": [{"id": x.id, "label": x.label, "latitude": x.latitude, "longitude": x.longitude} for x in db.scalars(select(SavedPlace).where(SavedPlace.user_id == uid).order_by(SavedPlace.id.desc()).limit(100))]})
            if not csrf_valid(): return jsonify({"error": "CSRF token is missing or invalid."}), 403
            body = request.get_json(silent=True) or {}
            try: lat, lon = float(body["latitude"]), float(body["longitude"])
            except (KeyError, TypeError, ValueError): return jsonify({"error": "Valid coordinates are required."}), 400
            if not (-90 <= lat <= 90 and -180 <= lon <= 180): return jsonify({"error": "Coordinates are outside valid bounds."}), 400
            item = SavedPlace(user_id=uid, label=str(body.get("label", "Saved place"))[:240], latitude=lat, longitude=lon); db.add(item); db.commit()
            return jsonify({"id": item.id}), 201

    @app.route("/api/account/routes", methods=["GET", "POST"])
    def account_routes():
        if factory is None: return unavailable()
        uid = session.get("user_id")
        if uid is None: return jsonify({"error": "Sign in to access saved routes."}), 401
        with account_session() as db:
            if request.method == "GET":
                return jsonify({"items": [{"id": x.id, "start": x.start_label, "end": x.end_label, "distance_m": x.distance_m} for x in db.scalars(select(SavedRoute).where(SavedRoute.user_id == uid).order_by(SavedRoute.id.desc()).limit(100))]})
            if not csrf_valid(): return jsonify({"error": "CSRF token is missing or invalid."}), 403
            body = request.get_json(silent=True) or {}
            try: distance = int(body["distance_m"]); geometry = body["geometry"]
            except (KeyError, TypeError, ValueError): return jsonify({"error": "A selected route geometry and distance are required."}), 400
            if distance < 0 or not isinstance(geometry, dict) or geometry.get("type") != "LineString" or len(geometry.get("coordinates", [])) < 2:
                return jsonify({"error": "Selected route geometry is invalid."}), 400
            item = SavedRoute(user_id=uid, start_label=str(body.get("start", "Start"))[:240], end_label=str(body.get("end", "Destination"))[:240], distance_m=distance, route_geojson=__import__("json").dumps(geometry)); db.add(item); db.commit()
            return jsonify({"id": item.id}), 201

    @app.delete("/api/account/places/<int:item_id>", defaults={"kind": "places"})
    @app.delete("/api/account/routes/<int:item_id>", defaults={"kind": "routes"})
    def delete_saved_item(kind, item_id):
        if factory is None:
            return unavailable()
        uid = session.get("user_id")
        if uid is None:
            return jsonify({"error": "Sign in to delete saved items."}), 401
        if not csrf_valid():
            return jsonify({"error": "CSRF token is missing or invalid."}), 403
        model = SavedPlace if kind == "places" else SavedRoute
        with account_session() as db:
            result = db.execute(delete(model).where(model.id == item_id, model.user_id == uid))
            if not result.rowcount:
                return jsonify({"error": "Saved item not found."}), 404
            db.commit()
        return "", 204

    @app.route("/api/account/search-history", methods=["GET", "POST"])
    def account_search_history():
        if factory is None: return unavailable()
        uid = session.get("user_id")
        if uid is None: return jsonify({"error": "Sign in to access search history."}), 401
        with account_session() as db:
            if request.method == "GET":
                return jsonify({"items": [{"id": x.id, "query": x.query_text} for x in db.scalars(select(SearchHistory).where(SearchHistory.user_id == uid).order_by(SearchHistory.id.desc()).limit(100))]})
            if not csrf_valid(): return jsonify({"error": "CSRF token is missing or invalid."}), 403
            query = str((request.get_json(silent=True) or {}).get("query", "")).strip()[:240]
            if not query: return jsonify({"error": "Search text is required."}), 400
            db.add(SearchHistory(user_id=uid, query_text=query)); db.commit(); return jsonify({"ok": True}), 201

    app.extensions["safeyatra_accounts"]["record_search"] = record_search
    return {"Base": Base, "User": User, "SavedPlace": SavedPlace, "SavedRoute": SavedRoute, "SearchHistory": SearchHistory}

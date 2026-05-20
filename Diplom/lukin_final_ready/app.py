import os
from datetime import datetime, timedelta
import re
from functools import wraps
from pathlib import Path
from typing import Any
from uuid import uuid4
from urllib.parse import urlparse

from flask import Flask, flash, jsonify, redirect, render_template, request, session, url_for
from flask_sqlalchemy import SQLAlchemy
from sqlalchemy import or_
from werkzeug.security import check_password_hash, generate_password_hash
from werkzeug.utils import secure_filename

BASE_DIR = Path(__file__).resolve().parent
UPLOAD_FOLDER = BASE_DIR / "static" / "uploads"
UPLOAD_FOLDER.mkdir(parents=True, exist_ok=True)

app = Flask(__name__)
app.config["SECRET_KEY"] = os.environ.get("SECRET_KEY", "lukin-development-secret")
app.config["SQLALCHEMY_DATABASE_URI"] = f"sqlite:///{BASE_DIR / 'shop.db'}"
app.config["SQLALCHEMY_TRACK_MODIFICATIONS"] = False
app.config["UPLOAD_FOLDER"] = str(UPLOAD_FOLDER)
app.config["MAX_CONTENT_LENGTH"] = 8 * 1024 * 1024
app.config["ALLOWED_EXTENSIONS"] = {"png", "jpg", "jpeg", "webp", "svg"}
app.config["ADMIN_USERNAME"] = os.environ.get("ADMIN_USERNAME", "lukin_admin").strip().lower()
app.config["ADMIN_PASSWORD"] = os.environ.get("ADMIN_PASSWORD", "Lukin2026!")
app.permanent_session_lifetime = timedelta(days=30)

# ----------------------------------------------------------------------------
# Database
# ----------------------------------------------------------------------------

db = SQLAlchemy(app)


class User(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    full_name = db.Column(db.String(120), nullable=False)
    username = db.Column(db.String(80), unique=True, index=True, nullable=False)
    phone = db.Column(db.String(30))
    city = db.Column(db.String(120))
    street = db.Column(db.String(120))
    house = db.Column(db.String(30))
    apartment = db.Column(db.String(30))
    address = db.Column(db.String(255))
    role = db.Column(db.String(20), default="user", nullable=False)
    password_hash = db.Column(db.String(255), nullable=False)
    created_at = db.Column(db.DateTime, default=datetime.utcnow, nullable=False)

    orders = db.relationship("Order", backref="user", lazy=True)

    def set_password(self, password: str) -> None:
        self.password_hash = generate_password_hash(password)

    def check_password(self, password: str) -> bool:
        return check_password_hash(self.password_hash, password)


class Category(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(80), unique=True, nullable=False)
    products = db.relationship("Product", backref="category", lazy=True)


class Product(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(120), nullable=False)
    description = db.Column(db.Text, nullable=False)
    price = db.Column(db.Float, nullable=False)
    image = db.Column(db.String(255))
    category_id = db.Column(db.Integer, db.ForeignKey("category.id"), nullable=False)
    is_active = db.Column(db.Boolean, default=True, nullable=False)
    created_at = db.Column(db.DateTime, default=datetime.utcnow, nullable=False)


class Order(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey("user.id"), nullable=True)
    customer_name = db.Column(db.String(120), nullable=False)
    phone = db.Column(db.String(30), nullable=False)
    delivery_method = db.Column(db.String(30), default="Самовывоз", nullable=False)
    payment_method = db.Column(db.String(40), default="Наличными при получении", nullable=False)
    city = db.Column(db.String(120))
    street = db.Column(db.String(120))
    house = db.Column(db.String(30))
    apartment = db.Column(db.String(30))
    address = db.Column(db.String(255), nullable=False)
    comment = db.Column(db.Text)
    total = db.Column(db.Float, nullable=False)
    status = db.Column(db.String(30), default="Новый", nullable=False)
    cancel_contact_phone = db.Column(db.String(30))
    cancel_note = db.Column(db.String(255))
    cancel_requested_at = db.Column(db.DateTime)
    created_at = db.Column(db.DateTime, default=datetime.utcnow, nullable=False)

    items = db.relationship("OrderItem", backref="order", lazy=True, cascade="all, delete-orphan")


class OrderItem(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    order_id = db.Column(db.Integer, db.ForeignKey("order.id"), nullable=False)
    product_id = db.Column(db.Integer, db.ForeignKey("product.id", ondelete="SET NULL"), nullable=True)
    product_name = db.Column(db.String(120), nullable=False)
    price = db.Column(db.Float, nullable=False)
    quantity = db.Column(db.Integer, nullable=False)
    subtotal = db.Column(db.Float, nullable=False)

    product = db.relationship("Product")


class SiteSetting(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    key = db.Column(db.String(80), unique=True, nullable=False)
    value = db.Column(db.String(255), nullable=False, default="")


# ----------------------------------------------------------------------------
# Helpers
# ----------------------------------------------------------------------------


def normalize_username(username: str) -> str:
    return username.strip().lower()


PHONE_RE = re.compile(r"^(?:\+7|8)\s?\(?\d{3}\)?[\s-]?\d{3}[\s-]?\d{2}[\s-]?\d{2}$")


def normalize_russian_phone(phone: str) -> str | None:
    value = phone.strip()
    if not value:
        return None
    digits = re.sub(r"\D", "", value)
    if len(digits) != 11 or digits[0] not in {"7", "8"}:
        return None
    return f"+7{digits[-10:]}"


def format_full_address(city: str = "", street: str = "", house: str = "", apartment: str = "") -> str:
    parts = [part for part in [city.strip(), street.strip(), f"д. {house.strip()}" if house.strip() else ""] if part]
    if apartment.strip():
        parts.append(f"кв. {apartment.strip()}")
    return ", ".join(parts)


def allowed_file(filename: str) -> bool:
    return "." in filename and filename.rsplit(".", 1)[1].lower() in app.config["ALLOWED_EXTENSIONS"]


def current_user() -> User | None:
    user_id = session.get("user_id")
    if not user_id:
        return None
    return db.session.get(User, user_id)


def get_setting(key: str, default: str = "") -> str:
    setting = SiteSetting.query.filter_by(key=key).first()
    return setting.value if setting else default


def set_setting(key: str, value: str) -> None:
    setting = SiteSetting.query.filter_by(key=key).first()
    if setting:
        setting.value = value
    else:
        db.session.add(SiteSetting(key=key, value=value))


def safe_next_target(target: str | None) -> str | None:
    if not target:
        return None
    target = target.strip()
    if target.startswith("/") and not target.startswith("//"):
        return target
    return None


def get_site_logo_url() -> str:
    logo_name = get_setting("site_logo", "")
    if logo_name:
        return url_for("static", filename=f"uploads/{logo_name}")
    return url_for("static", filename="logo.svg")


HOME_DEFAULTS = {
    "hero_kicker": "Премиальная мебель",
    "hero_title": "Современный магазин мебели с мягкой эстетикой и чистыми линиями",
    "hero_text": "L'ukin — это спокойный дизайн, продуманный каталог, корзина и оформление заказа в одном аккуратном интерфейсе.",
    "values_title": "Наши ценности",
    "values_item_1": "Качество и удобство",
    "values_item_2": "Нейтральная премиальная палитра",
    "values_item_3": "Удобный выбор мебели для дома",
    "values_image": "",
}


def home_setting(key: str) -> str:
    return get_setting(key, HOME_DEFAULTS.get(key, ""))


def get_home_settings() -> dict[str, str]:
    return {key: home_setting(key) for key in HOME_DEFAULTS}


def is_admin_user() -> bool:
    user = current_user()
    return bool(user and user.role == "admin")


def admin_required(view):
    @wraps(view)
    def wrapper(*args, **kwargs):
        user = current_user()
        if not user or user.role != "admin":
            flash("Нужен вход в аккаунт администратора")
            return redirect(url_for("auth_login", next=url_for("admin_dashboard")))
        return view(*args, **kwargs)

    return wrapper


def login_required(view):
    @wraps(view)
    def wrapper(*args, **kwargs):
        if not current_user():
            flash("Сначала войди в личный кабинет")
            return redirect(url_for("auth_login", next=request.path))
        return view(*args, **kwargs)

    return wrapper


def get_cart() -> dict[str, int]:
    return session.setdefault("cart", {})


def save_cart(cart: dict[str, int]) -> None:
    session["cart"] = cart
    session.modified = True


def build_cart_items(cart: dict[str, int]) -> tuple[list[dict[str, Any]], float]:
    ids = [int(pid) for pid in cart.keys() if pid.isdigit()]
    products = Product.query.filter(Product.id.in_(ids), Product.is_active.is_(True)).all() if ids else []

    items: list[dict[str, Any]] = []
    total = 0.0
    for product in products:
        qty = int(cart.get(str(product.id), 0))
        if qty <= 0:
            continue
        subtotal = float(product.price) * qty
        total += subtotal
        items.append({"product": product, "quantity": qty, "subtotal": subtotal})
    return items, total


def save_uploaded_file(file_storage, existing_filename: str | None = None) -> str:
    if not file_storage or not file_storage.filename:
        return existing_filename or ""
    if not allowed_file(file_storage.filename):
        raise ValueError("Допустимы только png, jpg, jpeg, webp, svg")

    filename = secure_filename(file_storage.filename)
    suffix = Path(filename).suffix.lower()
    unique_name = f"{uuid4().hex}{suffix}"
    file_storage.save(UPLOAD_FOLDER / unique_name)
    return unique_name


def remove_image(filename: str | None) -> None:
    if not filename:
        return
    file_path = UPLOAD_FOLDER / filename
    if file_path.exists():
        file_path.unlink()


def redirect_after_auth(user: User, next_target: str | None, default_target: str) -> str:
    safe_target = safe_next_target(next_target)
    if safe_target:
        return safe_target
    return default_target


@app.context_processor
def inject_globals():
    cart = get_cart()
    user = current_user()
    return {
        "cart_count": sum(cart.values()),
        "current_user": user,
        "is_admin": bool(user and user.role == "admin"),
        "site_logo_url": get_site_logo_url(),
        "home_settings": get_home_settings(),
    }


# ----------------------------------------------------------------------------
# Public routes
# ----------------------------------------------------------------------------


@app.route("/")
def index():
    category_id = request.args.get("category", type=int)
    q = request.args.get("q", "").strip()

    query = Product.query.filter_by(is_active=True)
    if category_id:
        query = query.filter_by(category_id=category_id)
    if q:
        query = query.filter(or_(Product.name.ilike(f"%{q}%"), Product.description.ilike(f"%{q}%")))

    products = query.order_by(Product.created_at.desc()).all()
    categories = Category.query.order_by(Category.name.asc()).all()
    featured = products[:3]
    return render_template(
        "index.html",
        products=products,
        featured=featured,
        categories=categories,
        selected_category=category_id,
        q=q,
    )


@app.route("/product/<int:product_id>")
def product_detail(product_id: int):
    product = Product.query.get_or_404(product_id)
    return render_template("product.html", product=product)


@app.route("/cart")
def cart_view():
    items, total = build_cart_items(get_cart())
    return render_template("cart.html", items=items, total=total, guest_mode=current_user() is None)


@app.route("/cart/add/<int:product_id>", methods=["POST"])
def cart_add(product_id: int):
    product = Product.query.get_or_404(product_id)
    quantity = max(1, request.form.get("quantity", 1, type=int) or 1)
    cart = get_cart()
    cart[str(product.id)] = min(99, cart.get(str(product.id), 0) + quantity)
    save_cart(cart)
    message = f"{product.name} добавлен в корзину"
    if request.headers.get("X-Requested-With") == "XMLHttpRequest":
        return jsonify({"ok": True, "message": message, "cart_count": sum(cart.values())})
    flash(message)
    return redirect(request.referrer or url_for("cart_view"))


@app.route("/cart/update", methods=["POST"])
def cart_update():
    cart = get_cart()
    for key, value in request.form.items():
        if not key.startswith("qty_"):
            continue
        product_id = key.replace("qty_", "")
        try:
            qty = int(value)
        except ValueError:
            qty = 0
        qty = max(0, min(99, qty))
        if qty == 0:
            cart.pop(product_id, None)
        else:
            cart[product_id] = qty
    save_cart(cart)
    flash("Корзина обновлена")
    return redirect(url_for("cart_view"))


@app.route("/cart/remove/<int:product_id>", methods=["POST"])
def cart_remove(product_id: int):
    cart = get_cart()
    cart.pop(str(product_id), None)
    save_cart(cart)
    flash("Товар удалён из корзины")
    return redirect(url_for("cart_view"))


@app.route("/checkout", methods=["GET", "POST"])
def checkout():
    if not current_user():
        flash("Сначала войди или зарегистрируйся, чтобы оформить заказ")
        return redirect(url_for("auth_login", next=url_for("cart_view")))

    cart = get_cart()
    if not cart:
        flash("Корзина пуста")
        return redirect(url_for("index"))

    items, total = build_cart_items(cart)
    user = current_user()

    if request.method == "POST":
        customer_name = request.form.get("customer_name", "").strip()
        phone_raw = request.form.get("phone", "").strip()
        phone = normalize_russian_phone(phone_raw)
        delivery_method = request.form.get("delivery_method", "Самовывоз")
        payment_method = request.form.get("payment_method", "Наличными при получении")
        comment = request.form.get("comment", "").strip()

        city = request.form.get("city", "").strip()
        street = request.form.get("street", "").strip()
        house = request.form.get("house", "").strip()
        apartment = request.form.get("apartment", "").strip()

        if not customer_name or not phone:
            flash("Введите имя и российский номер телефона")
            return render_template(
                "checkout.html",
                items=items,
                total=total,
                default_name=customer_name or (user.full_name if user else ""),
                default_phone=phone_raw or (user.phone if user and user.phone else ""),
                delivery_method=delivery_method,
                payment_method=payment_method,
                city=city,
                street=street,
                house=house,
                apartment=apartment,
            )

        pickup_address = "Москва, Дубининская улица, 25, стр. 1 • этаж 1"
        if delivery_method == "Самовывоз":
            address = pickup_address
            city = street = house = apartment = ""
        else:
            if not city or not street or not house:
                flash("Для доставки заполни город, улицу и дом")
                return render_template(
                    "checkout.html",
                    items=items,
                    total=total,
                    default_name=customer_name or (user.full_name if user else ""),
                    default_phone=phone_raw or (user.phone if user and user.phone else ""),
                    delivery_method=delivery_method,
                    city=city,
                    street=street,
                    house=house,
                    apartment=apartment,
                )
            address_parts = [city, street, f"д. {house}"]
            if apartment:
                address_parts.append(f"кв. {apartment}")
            address = ", ".join(address_parts)

        order = Order(
            user_id=user.id if user else None,
            customer_name=customer_name,
            phone=phone,
            delivery_method=delivery_method,
            payment_method=payment_method,
            city=city or None,
            street=street or None,
            house=house or None,
            apartment=apartment or None,
            address=address,
            comment=comment,
            total=total,
        )
        db.session.add(order)
        db.session.flush()

        for item in items:
            db.session.add(
                OrderItem(
                    order_id=order.id,
                    product_id=item["product"].id,
                    product_name=item["product"].name,
                    price=item["product"].price,
                    quantity=item["quantity"],
                    subtotal=item["subtotal"],
                )
            )

        db.session.commit()
        save_cart({})
        return render_template("order_success.html", order=order)

    return render_template(
        "checkout.html",
        items=items,
        total=total,
        default_name=user.full_name if user else "",
        default_phone=user.phone if user and user.phone else "",
        delivery_method="Самовывоз",
        payment_method="Наличными при получении",
        city="",
        street="",
        house="",
        apartment="",
    )


@app.route("/auth/register", methods=["GET", "POST"])
def auth_register():
    next_target = request.values.get("next", "")
    if request.method == "POST":
        full_name = request.form.get("full_name", "").strip()
        username = normalize_username(request.form.get("username", ""))
        phone_raw = request.form.get("phone", "").strip()
        city = request.form.get("city", "").strip()
        street = request.form.get("street", "").strip()
        house = request.form.get("house", "").strip()
        apartment = request.form.get("apartment", "").strip()
        address = format_full_address(city, street, house, apartment)
        password = request.form.get("password", "")
        password2 = request.form.get("password2", "")
        next_target = request.form.get("next", "")

        if not full_name or not username or not password:
            flash("Заполни имя, логин и пароль")
            return render_template("auth_register.html", next_target=next_target)
        if password != password2:
            flash("Пароли не совпадают")
            return render_template("auth_register.html", next_target=next_target)
        phone = normalize_russian_phone(phone_raw) if phone_raw else ""
        if phone_raw and not phone:
            flash("Введите российский номер телефона")
            return render_template("auth_register.html", next_target=next_target)
        if username == app.config["ADMIN_USERNAME"] or User.query.filter_by(username=username).first():
            flash("Логин уже занят")
            return render_template("auth_register.html", next_target=next_target)

        user = User(full_name=full_name, username=username, phone=phone or None, city=city or None, street=street or None, house=house or None, apartment=apartment or None, address=address, role="user")
        user.set_password(password)
        db.session.add(user)
        db.session.commit()

        session.permanent = True
        session["user_id"] = user.id
        flash("Аккаунт создан")
        safe_target = safe_next_target(next_target)
        return redirect(safe_target or url_for("cart_view"))

    return render_template("auth_register.html", next_target=next_target)


@app.route("/auth/login", methods=["GET", "POST"])
def auth_login():
    next_target = request.values.get("next", "")
    if request.method == "POST":
        username = normalize_username(request.form.get("username", ""))
        password = request.form.get("password", "")
        next_target = request.form.get("next", "")
        user = User.query.filter_by(username=username).first()
        if user and user.check_password(password):
            session.permanent = True
            session["user_id"] = user.id
            flash("Вход выполнен")
            return redirect(safe_next_target(next_target) or url_for("index"))
        flash("Неверный логин или пароль")
    return render_template("auth_login.html", next_target=next_target)


@app.route("/auth/logout")
def auth_logout():
    session.pop("user_id", None)
    session.pop("cart", None)
    flash("Вы вышли из аккаунта, корзина очищена")
    return redirect(url_for("index"))


@app.route("/login", methods=["GET", "POST"])
def login_alias():
    return auth_login()


@app.route("/register", methods=["GET", "POST"])
def register_alias():
    return auth_register()


@app.route("/logout")
def logout_alias():
    return auth_logout()


@app.route("/account", methods=["GET", "POST"])
@login_required
def account():
    user = current_user()
    if user is None:
        flash("Сначала войди в личный кабинет")
        return redirect(url_for("auth_login"))

    if request.method == "POST":
        user.full_name = request.form.get("full_name", "").strip() or user.full_name
        phone_raw = request.form.get("phone", "").strip()
        phone = normalize_russian_phone(phone_raw) if phone_raw else ""
        if phone_raw and not phone:
            flash("Введите российский номер телефона")
            return redirect(url_for("account"))
        user.phone = phone or None
        user.city = request.form.get("city", "").strip() or None
        user.street = request.form.get("street", "").strip() or None
        user.house = request.form.get("house", "").strip() or None
        user.apartment = request.form.get("apartment", "").strip() or None
        user.address = format_full_address(user.city or "", user.street or "", user.house or "", user.apartment or "")
        db.session.commit()
        flash("Профиль обновлён")
        return redirect(url_for("account"))

    orders = Order.query.filter_by(user_id=user.id).order_by(Order.created_at.desc()).all()
    return render_template("account.html", user=user, orders=orders)


@app.route("/admin/login")
def admin_login():
    return redirect(url_for("auth_login"))


@app.route("/account/order/<int:order_id>/cancel", methods=["POST"])
@login_required
def account_order_cancel(order_id: int):
    user = current_user()
    order = Order.query.get_or_404(order_id)
    if order.user_id != user.id:
        flash("Нельзя отменить чужой заказ")
        return redirect(url_for("account"))
    contact_phone_raw = request.form.get("contact_phone", "").strip()
    contact_phone = normalize_russian_phone(contact_phone_raw)
    if not contact_phone:
        flash("Укажи российский номер телефона для связи")
        return redirect(url_for("account"))
    if order.status in {"Отправлен", "Завершён", "Завершен", "Отменён", "Запрос на отмену"}:
        flash("Этот заказ уже нельзя отменить")
        return redirect(url_for("account"))

    order.cancel_contact_phone = contact_phone
    order.cancel_note = request.form.get("cancel_note", "").strip() or None
    order.cancel_requested_at = datetime.utcnow()
    order.status = "Запрос на отмену"
    db.session.commit()
    flash("Спасибо, мы обязательно свяжемся с вами в ближайшее время для уточнения информации")
    return redirect(url_for("account"))


# ----------------------------------------------------------------------------
# Admin
# ----------------------------------------------------------------------------


@app.route("/admin")
@admin_required
def admin_dashboard():
    products = Product.query.order_by(Product.created_at.desc()).all()
    orders = Order.query.order_by(Order.created_at.desc()).all()
    categories = Category.query.order_by(Category.name.asc()).all()
    users = User.query.order_by(User.created_at.desc()).all()
    logo_value = get_setting("site_logo", "")
    logo_url = url_for("static", filename=f"uploads/{logo_value}") if logo_value else url_for("static", filename="logo.svg")
    home_settings = get_home_settings()
    return render_template(
        "admin_dashboard.html",
        products=products,
        orders=orders,
        categories=categories,
        users=users,
        logo_url=logo_url,
        home_settings=home_settings,
    )


@app.route("/admin/logo", methods=["POST"])
@admin_required
def admin_logo_upload():
    current_logo = get_setting("site_logo", "")
    file = request.files.get("logo")
    try:
        new_logo = save_uploaded_file(file, current_logo)
    except ValueError as exc:
        flash(str(exc))
        return redirect(url_for("admin_dashboard"))

    if new_logo:
        if current_logo and current_logo != new_logo:
            remove_image(current_logo)
        set_setting("site_logo", new_logo)
        db.session.commit()
        flash("Логотип обновлён")
    else:
        flash("Выбери файл логотипа")
    return redirect(url_for("admin_dashboard"))


@app.route("/admin/site/update", methods=["POST"])
@admin_required
def admin_site_update():
    section = request.form.get("section", "").strip()
    if section not in {"hero", "values"}:
        flash("Неизвестный блок")
        return redirect(url_for("admin_dashboard"))

    if section == "hero":
        for key in ["hero_kicker", "hero_title", "hero_text"]:
            set_setting(key, request.form.get(key, "").strip())
        db.session.commit()
        flash("Главный блок обновлён")
        return redirect(url_for("index"))

    for key in ["values_title", "values_item_1", "values_item_2", "values_item_3"]:
        set_setting(key, request.form.get(key, "").strip())
    file = request.files.get("values_image")
    current_image = get_setting("values_image", "")
    try:
        new_image = save_uploaded_file(file, current_image)
    except ValueError as exc:
        flash(str(exc))
        return redirect(url_for("admin_dashboard"))
    if new_image and new_image != current_image:
        if current_image:
            remove_image(current_image)
        set_setting("values_image", new_image)
    db.session.commit()
    flash("Блок ценностей обновлён")
    return redirect(url_for("index"))


@app.route("/admin/category/add", methods=["POST"])
@admin_required
def admin_category_add():
    name = request.form.get("name", "").strip()
    if not name:
        flash("Название категории пустое")
        return redirect(url_for("admin_dashboard"))
    if Category.query.filter_by(name=name).first():
        flash("Такая категория уже есть")
        return redirect(url_for("admin_dashboard"))
    db.session.add(Category(name=name))
    db.session.commit()
    flash("Категория добавлена")
    return redirect(url_for("admin_dashboard"))


@app.route("/admin/product/new", methods=["GET", "POST"])
@admin_required
def admin_product_new():
    categories = Category.query.order_by(Category.name.asc()).all()
    if request.method == "POST":
        category_id = request.form.get("category_id", type=int)
        name = request.form.get("name", "").strip()
        description = request.form.get("description", "").strip()
        price_raw = request.form.get("price", "0").replace(",", ".")
        is_active = request.form.get("is_active") == "on"

        if not category_id:
            flash("Выбери категорию")
            return render_template("admin_product_form.html", product=None, categories=categories)
        if not name:
            flash("Название товара обязательно")
            return render_template("admin_product_form.html", product=None, categories=categories)

        try:
            price = float(price_raw)
        except ValueError:
            flash("Некорректная цена")
            return render_template("admin_product_form.html", product=None, categories=categories)

        file = request.files.get("image")
        try:
            image_name = save_uploaded_file(file)
        except ValueError as exc:
            flash(str(exc))
            return render_template("admin_product_form.html", product=None, categories=categories)

        product = Product(
            name=name,
            description=description,
            price=price,
            image=image_name,
            category_id=category_id,
            is_active=is_active,
        )
        db.session.add(product)
        db.session.commit()
        flash("Товар добавлен")
        return redirect(url_for("admin_dashboard"))

    return render_template("admin_product_form.html", product=None, categories=categories)


@app.route("/admin/product/<int:product_id>/edit", methods=["GET", "POST"])
@admin_required
def admin_product_edit(product_id: int):
    product = Product.query.get_or_404(product_id)
    categories = Category.query.order_by(Category.name.asc()).all()
    if request.method == "POST":
        product.name = request.form.get("name", "").strip()
        product.description = request.form.get("description", "").strip()
        price_raw = request.form.get("price", "0").replace(",", ".")
        product.category_id = request.form.get("category_id", type=int)
        product.is_active = request.form.get("is_active") == "on"

        if not product.name:
            flash("Название товара обязательно")
            return render_template("admin_product_form.html", product=product, categories=categories)

        try:
            product.price = float(price_raw)
        except ValueError:
            flash("Некорректная цена")
            return render_template("admin_product_form.html", product=product, categories=categories)

        file = request.files.get("image")
        if file and file.filename:
            try:
                new_image = save_uploaded_file(file, product.image)
            except ValueError as exc:
                flash(str(exc))
                return render_template("admin_product_form.html", product=product, categories=categories)
            if new_image != product.image:
                remove_image(product.image)
                product.image = new_image

        db.session.commit()
        flash("Товар обновлён")
        return redirect(url_for("admin_dashboard"))

    return render_template("admin_product_form.html", product=product, categories=categories)


@app.route("/admin/product/<int:product_id>/delete", methods=["POST"])
@admin_required
def admin_product_delete(product_id: int):
    product = Product.query.get_or_404(product_id)
    remove_image(product.image)
    OrderItem.query.filter_by(product_id=product.id).update({"product_id": None}, synchronize_session=False)
    db.session.delete(product)
    db.session.commit()
    flash("Товар удалён")
    return redirect(url_for("admin_dashboard"))


@app.route("/admin/order/<int:order_id>/status", methods=["POST"])
@admin_required
def admin_order_status(order_id: int):
    order = Order.query.get_or_404(order_id)
    order.status = request.form.get("status", order.status)
    db.session.commit()
    flash("Статус заказа обновлён")
    return redirect(url_for("admin_dashboard"))


@app.errorhandler(404)
def not_found(_):
    return render_template("404.html"), 404


# ----------------------------------------------------------------------------
# Init data
# ----------------------------------------------------------------------------


with app.app_context():
    db.create_all()

    if not SiteSetting.query.filter_by(key="site_logo").first():
        db.session.add(SiteSetting(key="site_logo", value=""))
    for key, value in HOME_DEFAULTS.items():
        if not SiteSetting.query.filter_by(key=key).first():
            db.session.add(SiteSetting(key=key, value=value))
    db.session.commit()

    if not Category.query.first():
        for name in ["Диваны", "Кровати", "Столы", "Стулья", "Шкафы", "Комоды", "Тумбы"]:
            db.session.add(Category(name=name))
        db.session.commit()

    admin = User.query.filter_by(role="admin").first()
    if not admin:
        admin = User(
            full_name="Лукин Иван",
            username=app.config["ADMIN_USERNAME"],
            phone="",
            address="",
            role="admin",
        )
        admin.set_password(app.config["ADMIN_PASSWORD"])
        db.session.add(admin)
        db.session.commit()

    if not Product.query.first():
        sofa = Category.query.filter_by(name="Диваны").first()
        bed = Category.query.filter_by(name="Кровати").first()
        table = Category.query.filter_by(name="Столы").first()
        db.session.add_all([
            Product(
                name="Диван L'ukin Nord",
                description="Мягкий диван с чистыми линиями и уютной посадкой для современной гостиной.",
                price=49990,
                image="",
                category_id=sofa.id if sofa else 1,
            ),
            Product(
                name="Кровать L'ukin Loft",
                description="Минималистичная кровать с мягким изголовьем и спокойной древесной фактурой.",
                price=43990,
                image="",
                category_id=bed.id if bed else 2,
            ),
            Product(
                name="Стол L'ukin Oak",
                description="Практичный стол для кухни или кабинета в лаконичной скандинавской стилистике.",
                price=21990,
                image="",
                category_id=table.id if table else 3,
            ),
        ])
        db.session.commit()

    # Lightweight migration for older local DB copies
    try:
        with db.engine.begin() as conn:
            cols = {row[1] for row in conn.exec_driver_sql('PRAGMA table_info("order")').fetchall()}
            if 'payment_method' not in cols:
                conn.exec_driver_sql('ALTER TABLE "order" ADD COLUMN payment_method VARCHAR(40) NOT NULL DEFAULT "Наличными при получении"')
    except Exception:
        pass


if __name__ == "__main__":
    app.run(debug=True)

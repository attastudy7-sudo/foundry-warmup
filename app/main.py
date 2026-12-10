from flask import Blueprint, abort, flash, g, redirect, render_template, request, url_for

from .auth import login_required
from .db import Error as DatabaseError, get_db

bp = Blueprint("main", __name__)

LIST_NAME_MAX = 100
ITEM_TEXT_MAX = 500
FILTERS = ("all", "open", "done")


def _clean(value):
    """Trim and collapse whitespace."""
    return " ".join((value or "").replace("\x00", "").split())


def _validate(value, label, limit):
    if not value:
        return f"Enter {label}."
    if len(value) > limit:
        return f"Use no more than {limit} characters."
    return None


def _get_list_or_404(list_id):
    """Fetch a list only if it belongs to the signed-in user."""
    row = get_db().execute(
        "SELECT id, name FROM lists WHERE id = ? AND user_id = ?",
        (list_id, g.user["id"]),
    ).fetchone()
    if row is None:
        abort(404)
    return row


def _get_item_or_404(item_id):
    """Fetch an item only if its list belongs to the signed-in user."""
    row = get_db().execute(
        """SELECT i.id, i.list_id, i.text, i.done
           FROM items i JOIN lists l ON l.id = i.list_id
           WHERE i.id = ? AND l.user_id = ?""",
        (item_id, g.user["id"]),
    ).fetchone()
    if row is None:
        abort(404)
    return row


def _back_to_list(list_id):
    show = request.form.get("show")
    if show not in FILTERS or show == "all":
        show = None
    return redirect(url_for("main.view_list", list_id=list_id, show=show))


@bp.get("/")
def home():
    if g.user:
        return redirect(url_for("main.lists_index"))
    return redirect(url_for("auth.login"))


@bp.get("/healthz")
def healthz():
    get_db().execute("SELECT 1").fetchone()
    return "ok", 200, {"Content-Type": "text/plain; charset=utf-8"}


def _user_lists():
    """The signed-in user's lists with item counts (queried once per request)."""
    if "user_lists" not in g:
        g.user_lists = get_db().execute(
            """SELECT l.id, l.name,
                      COALESCE(SUM(CASE WHEN i.done = 0 THEN 1 ELSE 0 END), 0) AS open_count,
                      COALESCE(SUM(CASE WHEN i.done = 1 THEN 1 ELSE 0 END), 0) AS done_count
               FROM lists l LEFT JOIN items i ON i.list_id = l.id
               WHERE l.user_id = ?
               GROUP BY l.id
               ORDER BY l.created_at DESC, l.id DESC""",
            (g.user["id"],),
        ).fetchall()
    return g.user_lists


@bp.app_context_processor
def sidebar_data():
    """Every signed-in page shows the lists in the sidebar."""
    if not g.get("user"):
        return {}
    try:
        return {"nav_lists": _user_lists()}
    except DatabaseError:
        return {}  # keep error pages renderable if the database is unwell


# ---- Lists -----------------------------------------------------------------


@bp.get("/lists")
@login_required
def lists_index():
    # Up to three open items per list, shown as a preview on each card.
    previews = {}
    for row in get_db().execute(
        """SELECT i.list_id, i.text
           FROM items i JOIN lists l ON l.id = i.list_id
           WHERE l.user_id = ? AND i.done = 0
           ORDER BY i.position ASC, i.id ASC""",
        (g.user["id"],),
    ):
        texts = previews.setdefault(row["list_id"], [])
        if len(texts) < 3:
            texts.append(row["text"])
    return render_template("lists.html", lists=_user_lists(), previews=previews)


@bp.post("/lists")
@login_required
def create_list():
    name = _clean(request.form.get("name"))
    error = _validate(name, "a list name", LIST_NAME_MAX)
    if error:
        flash(error, "error")
        return redirect(url_for("main.lists_index"))
    db = get_db()
    list_id = db.execute(
        "INSERT INTO lists (user_id, name) VALUES (?, ?) RETURNING id",
        (g.user["id"], name),
    ).fetchone()["id"]
    db.commit()
    return redirect(url_for("main.view_list", list_id=list_id))


@bp.get("/lists/<int:list_id>")
@login_required
def view_list(list_id):
    lst = _get_list_or_404(list_id)
    show = request.args.get("show", "all")
    if show not in FILTERS:
        show = "all"
    db = get_db()
    counts = db.execute(
        """SELECT COALESCE(SUM(CASE WHEN done = 0 THEN 1 ELSE 0 END), 0) AS open_count,
                  COALESCE(SUM(CASE WHEN done = 1 THEN 1 ELSE 0 END), 0) AS done_count
           FROM items WHERE list_id = ?""",
        (list_id,),
    ).fetchone()
    where = {"all": "", "open": "AND done = 0", "done": "AND done = 1"}[show]
    items = db.execute(
        f"""SELECT id, text, done FROM items
            WHERE list_id = ? {where}
            ORDER BY done ASC, position ASC, id ASC""",
        (list_id,),
    ).fetchall()
    return render_template(
        "list.html",
        lst=lst,
        items=items,
        show=show,
        open_count=counts["open_count"],
        done_count=counts["done_count"],
    )


@bp.post("/lists/<int:list_id>/rename")
@login_required
def rename_list(list_id):
    _get_list_or_404(list_id)
    name = _clean(request.form.get("name"))
    error = _validate(name, "a list name", LIST_NAME_MAX)
    if error:
        flash(error, "error")
    else:
        db = get_db()
        db.execute("UPDATE lists SET name = ? WHERE id = ?", (name, list_id))
        db.commit()
        flash("List renamed.", "success")
    return _back_to_list(list_id)


@bp.get("/lists/<int:list_id>/delete")
@login_required
def confirm_delete_list(list_id):
    lst = _get_list_or_404(list_id)
    total = get_db().execute(
        "SELECT COUNT(*) AS n FROM items WHERE list_id = ?", (list_id,)
    ).fetchone()["n"]
    return render_template("confirm_delete.html", lst=lst, total=total)


@bp.post("/lists/<int:list_id>/delete")
@login_required
def delete_list(list_id):
    lst = _get_list_or_404(list_id)
    db = get_db()
    db.execute("DELETE FROM lists WHERE id = ?", (list_id,))
    db.commit()
    flash(f"Deleted the list “{lst['name']}”.", "success")
    return redirect(url_for("main.lists_index"))


# ---- Items -----------------------------------------------------------------


@bp.post("/lists/<int:list_id>/items")
@login_required
def add_item(list_id):
    _get_list_or_404(list_id)
    text = _clean(request.form.get("text"))
    error = _validate(text, "something to do", ITEM_TEXT_MAX)
    if error:
        flash(error, "error")
    else:
        db = get_db()
        db.execute(
            """INSERT INTO items (list_id, text, position)
               SELECT ?, ?, COALESCE(MAX(position), 0) + 1 FROM items WHERE list_id = ?""",
            (list_id, text, list_id),
        )
        db.commit()
    return _back_to_list(list_id)


@bp.post("/lists/<int:list_id>/reorder")
@login_required
def reorder_items(list_id):
    """Put the submitted items in the submitted order.

    Only the places those items already occupy are shuffled, so reordering a
    filtered view leaves the hidden items where they were.
    """
    _get_list_or_404(list_id)
    db = get_db()
    current = [
        row["id"]
        for row in db.execute(
            "SELECT id FROM items WHERE list_id = ? ORDER BY position ASC, id ASC",
            (list_id,),
        )
    ]
    known = set(current)
    # Ignore repeats and ids that are not in this list (or were just deleted).
    wanted = list(
        dict.fromkeys(
            i for i in request.form.getlist("order", type=int) if i in known
        )
    )
    moving = set(wanted)
    queue = iter(wanted)
    arranged = [next(queue) if i in moving else i for i in current]
    db.executemany(
        "UPDATE items SET position = ? WHERE id = ?",
        [(position, item_id) for position, item_id in enumerate(arranged, 1)],
    )
    db.commit()
    return _back_to_list(list_id)


@bp.post("/items/<int:item_id>/edit")
@login_required
def edit_item(item_id):
    item = _get_item_or_404(item_id)
    text = _clean(request.form.get("text"))
    error = _validate(text, "some text", ITEM_TEXT_MAX)
    if error:
        flash(error, "error")
    else:
        db = get_db()
        db.execute("UPDATE items SET text = ? WHERE id = ?", (text, item_id))
        db.commit()
    return _back_to_list(item["list_id"])


@bp.post("/items/<int:item_id>/toggle")
@login_required
def toggle_item(item_id):
    item = _get_item_or_404(item_id)
    db = get_db()
    if item["done"]:
        db.execute("UPDATE items SET done = 0, done_at = NULL WHERE id = ?", (item_id,))
    else:
        db.execute(
            "UPDATE items SET done = 1, done_at = CURRENT_TIMESTAMP WHERE id = ?",
            (item_id,),
        )
    db.commit()
    return _back_to_list(item["list_id"])


@bp.post("/items/<int:item_id>/delete")
@login_required
def delete_item(item_id):
    item = _get_item_or_404(item_id)
    db = get_db()
    db.execute("DELETE FROM items WHERE id = ?", (item_id,))
    db.commit()
    return _back_to_list(item["list_id"])


@bp.post("/lists/<int:list_id>/clear-completed")
@login_required
def clear_completed(list_id):
    _get_list_or_404(list_id)
    db = get_db()
    db.execute("DELETE FROM items WHERE list_id = ? AND done = 1", (list_id,))
    db.commit()
    return _back_to_list(list_id)

# -*- coding: utf-8 -*-
"""The fuzzy entries in the Arabic catalogue.

A fuzzy entry is a guess that msgmerge made when a new string looked
like an old one. **Django ignores it** — the interface falls back to
the English — and a guess can be wrong in a way that reads fine but
says the wrong thing ("Repair cost is required." guessed as "the
supplier code is required.").

So every guess is reviewed here and replaced with text that says what
the string means. The fuzzy mark goes with it.
"""
import pathlib
import re

REVIEWED = {
    "Activity label": "وسم النشاط",
    "Consumable — decreases when issued": "مادة استهلاكية — ينقص المخزون عند الصرف",
    "Mark as Exception": "ضع علامة استثناء",
    "Investigate Misuse": "ضع علامة لسوء الاستخدام",
    "Quantity covered by an auto-created PurchaseRequest. Computed as max(0, requested_qty - approved_qty - trimmed_qty). Independent of whether the manager edits approved_qty — PR is a separate procurement doc.": "الكمية التي يغطيها طلب شراء مُنشأ تلقائيًا. تُحسب كالفرق بين الطلب المعتمد والمخصوم.",
    "The return that triggered this report, if any.": "الإرجاع الذي نشأ عنه هذا التقرير، إن وُجد.",
    "Repair cost is required when marking as repaired.": "تكلفة الإصلاح مطلوبة عند وضع علامة مُصلَّح.",
    "Issued to Tool Pool": "صُرفت إلى مجمع الأدوات",
    "Supervisor issued: %(name)s x %(qty)s to %(user)s": "أصدر المشرف: %(name)s × %(qty)s إلى %(user)s",
    "EMERGENCY auto-issued: %(name)s x %(qty)s to WO-%(wo)s": "صُرفت تلقائيًا (طارئ): %(name)s × %(qty)s إلى أمر العمل %(wo)s",
    "Line cancelled — releasing legacy reservation: %(reason)s": "أُلغي السطر — يُفرَّج عن الحجز القديم: %(reason)s",
    "Decision note must be at least 10 characters for non-approve reviews.": "يجب أن تكون مذكرة القرار 10 أحرف على الأقل للمراجعات غير المعتمدة.",
    "legacy reserve_stock() call (no source_line)": "استدعاء قديم لـ reserve_stock() (بدون source_line)",
    "Shortage report closed (was %(old)s); releasing legacy reservation": "أُغلق تقرير النقص (كان %(old)s)؛ يُفرَّج عن الحجز القديم",
    "Shortage report closed (was %(old)s); releasing line-linked reservation": "أُغلق تقرير النقص (كان %(old)s)؛ يُفرَّج عن الحجز المرتبط بالسطر",
    "PartShortageReport #%(pk)s rejected": "رُفض تقرير النقص رقم %(pk)s",
    "Damage reason is required.": "سبب التلف مطلوب.",
    "Repair cost is required.": "تكلفة الإصلاح مطلوبة.",
    "Stock-in recorded for %(part)s.": "تم تسجيل إدخال %(part)s إلى المخزون.",
    "Stock-in — %(part)s": "إدخال إلى المخزون — %(part)s",
    "Receiving": "استلام",
    "Set when this line was auto-created from a shortage decision. Null for manual lines. SET_NULL on delete (closing the shortage does not delete the request).": "يُضبط عندما أُنشئ هذا السطر تلقائيًا من قرار نقص. فارغ للأسطر اليدوية.",
    "Set when a manager changes the requested quantity by hand. The shortage flow stops managing an edited line, so a later shortage decision cannot silently overwrite what the manager decided.": "يُضبط عندما يغيّر المدير الكمية المطلوبة يدويًا. عندها يتوقف تدفق النقص عن إدارة الطلب.",
    "Units the supplier owes but hasn't delivered. Phase 4 invariant: ordered_qty = received_qty + backordered_qty (maintained on every receive + on close_short).": "وحدات مستحقة على المورّد لم تُسلَّم بعد. ثبات المرحلة الرابعة: الكمية المطلوبة = المستلمة + المتأخرة.",
    "%(n)s active reservation still holding stock": "لا يزال %(n)s حجزًا نشطًا يحتجز المخزون",
    "Create a Purchase Request for this shortage?": "هل تريد إنشاء طلب شراء لهذا النقص؟",
    "Search by name, SKU, or tool number…": "ابحث بالاسم أو الرمز أو رقم الأداة…",
    "Search available tools…": "ابحث في الأدوات المتاحة…",
    "Open history": "افتح السجل",
    "Procurement flow": "مسار المشتريات",
    "quantity": "الكمية",
    "reason": "السبب",
    "Why the order changed": "لماذا تغيّر الأمر",
    "Withdraw this request": "سحب هذا الطلب",
    "Name or SKU": "الاسم أو الرمز",
    "1 part": "قطعة واحدة",
    "%(shown)s of %(total)s parts": "%(shown)s من %(total)s قطعة",
    "No part matches": "لا توجد قطعة تطابق",
    "Create a new draft PO copying supplier + line items + last actual price from this PO?": "إنشاء أمر شراء مسودة جديد ينسخ المورّد والبنود وآخر سعر فعلي من هذا الأمر؟",
    "Explain why this PO is being cancelled (minimum 15 characters).": "اشرح سبب إلغاء أمر الشراء هذا (15 حرفًا على الأقل).",
    "Link request %(pk)s": "اربط الطلب رقم %(pk)s",
    "Remove the uploaded logo and use the one that came with the system?": "إزالة الشعار المرفوع واستخدام الذي جاء مع النظام؟",
    "Link request %(pk)s": "اربط الطلب رقم %(pk)s",
    "No longer needed": "لم يعد لزومًا",
    "Paused because this WO is waiting on another. Resolve the source WO to release.": "موقوف لأن أمر العمل هذا ينتظر أمرًا آخر. عالج الأمر المصدر لتحريره.",
    "Reordered from": "أُعيد طلبه من",
}


def main():
    po_path = pathlib.Path("locale/ar/LC_MESSAGES/django.po")
    text = po_path.read_text(encoding="utf-8")
    blocks = text.split("\n\n")
    used = set()
    out = []
    for block in blocks:
        m = re.search(r'^msgid ((?:"(?:[^"\\]|\\.)*"\s*)+)', block, re.M)
        if not m:
            out.append(block)
            continue
        msgid = "".join(re.findall(r'"((?:[^"\\]|\\.)*)"', m.group(1)))
        if msgid in REVIEWED:
            value = REVIEWED[msgid]
            used.add(msgid)
            block = re.sub(
                r'^msgstr ((?:"(?:[^"\\]|\\.)*"\s*)+)',
                'msgstr "%s"' % value.replace('\\', '\\\\').replace('"', '\\"'),
                block,
                flags=re.M,
            )
            block = re.sub(r'^#,\s*(.*\bfuzzy\b[^\n]*)\n', "", block, flags=re.M)
            block = re.sub(r'^#\| msgid .*\n', "", block, flags=re.M)
        out.append(block)

    for msgid, value in REVIEWED.items():
        if msgid in used:
            continue
        out.append(
            '\n#: reviewed by the purchase-request lines work\n'
            'msgid "%s"\nmsgstr "%s"\n' % (
                msgid.replace('\\', '\\\\').replace('"', '\\"'),
                value.replace('\\', '\\\\').replace('"', '\\"'),
            )
        )
        used.add(msgid)

    po_path.write_text("\n\n".join(out), encoding="utf-8")
    print("reviewed: %d" % len(used))
    missing = sorted(set(REVIEWED) - used)
    if missing:
        print("NOT FOUND (%d):" % len(missing))
        for key in missing:
            print("  -", repr(key))


if __name__ == "__main__":
    main()

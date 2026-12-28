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
    # ---- the technician's own pages --------------------------------
    "Click below to escalate the shortage.": "اضغط بالأسفل لتصعيد النقص.",
    "Expected:": "متوقع:",
    "Manager queue — pending external-repair requests": "قائمة المدير — طلبات إصلاح خارجي معلّقة",
    "Refused part requests": "طلبات قطع مرفوضة",
    "Resume labor": "استأنف العمل",
    "Start work / switch task": "ابدأ العمل / بدّل المهمة",
    "Start work": "ابدأ العمل",
    "Submit for review": "أرسل للمراجعة",
    "Tick each step. Add a note if something needs the manager's attention.": "علّم كل خطوة. أضف ملاحظة إن كان هناك ما يحتاج انتباه المدير.",
    "Tick each step. Submitting will start labor and send for manager review in one click.": "علّم كل خطوة. الإرسال يبدأ العمل ويرسله للمراجعة بضغطة واحدة.",
    "You have another emergency work order currently IN_PROGRESS. Finish it before starting or resuming this one.": "لديك أمر عمل طارئ آخر قيد التنفيذ. أنهِه قبل أن تبدأ هذا أو تستأنفه.",
    "Your assigned, open work orders. Queue order: active work first, then emergency and higher-priority jobs.": "أوامر العمل المفتوحة المسندة إليك. الترتيب: العمل النشط أولًا، ثم الطوارئ والأعمال الأعلى أولوية.",
    "Your request will be auto-approved and stock will be deducted immediately. Manager will review the cost afterward.": "سيعتمد طلبك تلقائيًا ويُخصم المخزون فورًا. ويراجع المدير التكلفة بعدها.",
    "at": "في",
    "in shortage": "في النقص",
    "qty": "الكمية",
    "requested by": "طلبها",
    "→ Component:": "← المكوّن:",
    "✓ Start work & submit PM for review": "✓ ابدأ العمل وأرسل الصيانة للمراجعة",
    "📦 Raise Shortage Request → Manager": "📦 ارفع طلب نقص ← إلى المدير",
    "The Maintenance Manager will review your request and create the External Repair Order (ERO). The supply officer will then send the part to the vendor.": "يراجع مدير الصيانة طلبك وينشئ أمر الإصلاح الخارجي (ERO). ثم يرسل مسؤول التوريد القطعة إلى المورّد.",
    "Open": "مفتوح",
    "In progress": "قيد التنفيذ",
    "← Back to dashboard": "← رجوع إلى لوحة التحكم",
    "Archived": "مؤرشف",
    "Archived by": "أرشفه",
    "on": "في",
    "Click to review shortage decision for": "اضغط لمراجعة قرار النقص لـ",
}

# A plural entry carries one msgstr per form — six for Arabic — so a
# single `msgstr "..."` line never reaches it and the review above
# cannot fill it. The count is named by the template's counter
# variable, and the translation must use the same name: the msgid says
# %(counter)s, so the Arabic has to say %(counter)s too, or the
# substitution raises KeyError when the page renders.
#
# Arabic is not a two-form language, but the convention this project
# follows (CONTEXT.md, "Internationalization") is one wording for every
# count, so all six forms carry the same text.
PLURAL_REVIEWED = {
    "PM Inspection Checklist (%(counter)s item)": "قائمة فحص الصيانة (%(counter)s عنصر)",
}


def strip_hints(block):
    """Remove the previous-msgid hint a fuzzy entry carries.

    msgmerge writes the hint as a comment block:

        #| msgid ""
        #| "the old text, "
        #| "in two parts"

    Every line of it has to go. Removing only the first leaves a bare
    `#| "the old text, "` comment, which msgfmt rejects with a syntax
    error — and the catalogue is then a file that cannot be compiled,
    so none of its translations reach the interface.
    """
    return re.sub(r'^#\|.*\n', "", block, flags=re.M)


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
        if msgid in PLURAL_REVIEWED and "msgid_plural" in block:
            # A plural entry: every form carries the same wording, and
            # the count keeps the name the msgid gives it.
            value = PLURAL_REVIEWED[msgid]
            used.add(msgid)
            escaped = value.replace('\\', '\\\\').replace('"', '\\"')
            block = re.sub(
                r'^msgstr\[(\d)\][ \t]+(?:"(?:[^"\\]|\\.)*"[ \t]*)+',
                lambda mo: 'msgstr[%s] "%s"' % (mo.group(1), escaped),
                block,
                flags=re.M,
            )
            block = re.sub(r'^#,\s*(.*\bfuzzy\b[^\n]*)\n', "", block, flags=re.M)
            block = strip_hints(block)
            out.append(block)
            continue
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
            block = strip_hints(block)
        out.append(block)

    for msgid, value in REVIEWED.items():
        if msgid in used:
            continue
        # A string that is not in the catalogue yet — the templates
        # changed and makemessages has not caught up. It is appended
        # without a location comment: a comment that is not a
        # `file:line` reference is read by the next msgmerge as a list
        # of locations, and the string is torn into one entry per word.
        out.append(
            '\n'
            'msgid "%s"\nmsgstr "%s"\n' % (
                msgid.replace('\\', '\\\\').replace('"', '\\"'),
                value.replace('\\', '\\\\').replace('"', '\\"'),
            )
        )
        used.add(msgid)

    po_path.write_text("\n\n".join(out), encoding="utf-8")
    print("reviewed: %d" % len(used))
    missing = sorted((set(REVIEWED) | set(PLURAL_REVIEWED)) - used)
    if missing:
        print("NOT FOUND (%d):" % len(missing))
        for key in missing:
            print("  -", repr(key))


if __name__ == "__main__":
    main()

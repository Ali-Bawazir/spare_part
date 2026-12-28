# -*- coding: utf-8 -*-
"""The Arabic for the procurement messages the interface still shows in
English.

Same convention as the template translations: the msgid as it appears
in the source, the Arabic beside it. Fuzzy entries are guesses that
Django ignores, so they are replaced outright.
"""
import pathlib
import re

TRANSLATIONS = {
    # ---- the allocations -------------------------------------------------
    "The allocated quantity cannot be negative.": "لا يمكن أن تكون الكمية المخصصة سالبة.",
    "The allocated quantity must be more than zero.": "يجب أن تكون الكمية المخصصة أكبر من صفر.",
    "The quantity to reallocate must be more than zero.": "يجب أن تكون الكمية المعاد تخصيصها أكبر من صفر.",
    "The quantity to reverse must be more than zero.": "يجب أن تكون الكمية المعكوسة أكبر من صفر.",
    "The quantity to transfer must be more than zero.": "يجب أن تكون الكمية المنقولة أكبر من صفر.",
    "The received quantity cannot be negative.": "لا يمكن أن تكون الكمية المستلمة سالبة.",
    "The requested quantity cannot be negative.": "لا يمكن أن تكون الكمية المطلوبة سالبة.",
    "That would receive more than the %(allocated)s allocated for this destination.": "سيؤدي ذلك إلى استلام أكثر من %(allocated)s المخصصة لهذه الوجهة.",
    "An allocation for a request must name the line of the request.": "يجب أن يحدد تخصيص طلب سطر الطلب الذي يخصه.",
    "That request has several lines: name the line you mean.": "هذا الطلب له عدة أسطر: حدّد السطر الذي تقصده.",
    "That would allocate more than request #%(pk)s asked for.": "سيؤدي ذلك إلى تخصيص أكثر مما طلبه الطلب رقم %(pk)s.",
    "That would allocate more than the ordered quantity of this line.": "سيؤدي ذلك إلى تخصيص أكثر من الكمية المطلوبة في هذا السطر.",
    "That would allocate %(qty)s against request #%(pk)s, which asked for %(asked)s (%(left)s is still free). Revise the request first.": "سيؤدي ذلك إلى تخصيص %(qty)s على الطلب رقم %(pk)s الذي طلب %(asked)s (المتبقي %(left)s). عدّل الطلب أولًا.",
    "That would allocate %(qty)s on this line, but only %(left)s is left of the ordered %(ordered)s.": "سيؤدي ذلك إلى تخصيص %(qty)s على هذا السطر، والمتبقي منه %(left)s فقط من %(ordered)s المطلوبة.",
    "%(allocated)s is already allocated against this line; it cannot be reduced below that.": "%(allocated)s مخصصة بالفعل لهذا السطر؛ لا يمكن أن ينزل عن ذلك.",
    "%(received)s has already arrived for this allocation; it cannot be reduced below that. Transfer or reverse it instead.": "وصل %(received)s بالفعل لهذا التخصيص؛ لا يمكن أن ينزل عن ذلك. انقله أو اعكسه بدلًا من ذلك.",
    "%(movable)s has arrived and is not yet issued; %(wanted)s cannot be transferred.": "وصل %(movable)s ولم يُصرف بعد؛ لا يمكن نقل %(wanted)s.",
    "Only %(issued)s was issued against this allocation.": "صُرف %(issued)s فقط من هذا التخصيص.",
    "Only %(outstanding)s has not arrived yet; %(wanted)s cannot be moved.": "لم يصل سوى %(outstanding)s بعد؛ لا يمكن نقل %(wanted)s.",
    "This allocation already has received or issued quantity; transfer or reverse it instead of changing it.": "لهذا التخصيص كمية مستلمة أو مصروفة بالفعل؛ انقله أو اعكسه بدلًا من تغييره.",
    "This allocation was cancelled; it cannot be changed.": "أُلغي هذا التخصيص؛ لا يمكن تغييره.",
    "Returned to the warehouse from WO-%(wo)s": "أُعيد إلى المخزون من أمر العمل %(wo)s",
    "Reversed: the parts were issued to the wrong work order.": "عُكست: صُرفت القطع إلى أمر العمل الخطأ.",

    # ---- the request's lines ---------------------------------------------
    "%(sku)s is already on a purchase order and cannot be removed from the request.": "%(sku)s موجودة بالفعل في أمر شراء ولا يمكن إزالتها من الطلب.",
    "Part of this request is already on a purchase order. Cancel the order instead — the supplier has been asked for it.": "جزء من هذا الطلب موجود بالفعل في أمر شراء. ألغِ الأمر بدلًا من ذلك — فالمورّد قد طُلب منه.",
    "The ordered quantity must be more than zero.": "يجب أن تكون الكمية المطلوبة أكبر من صفر.",
    "%(received)s has already arrived on this line; the ordered quantity cannot go below it.": "وصل %(received)s بالفعل على هذا السطر؛ لا يمكن أن تنزل الكمية المطلوبة عن ذلك.",
    "%(promised)s of this line is already promised to a destination; the ordered quantity cannot go below it. Change the allocation first.": "%(promised)s من هذا السطر مخصصة بالفعل لوجهة؛ لا يمكن أن تنزل الكمية المطلوبة عن ذلك. غيّر التخصيص أولًا.",
    "%(promised)s of this line is promised to a destination; it cannot be removed until the promise is released.": "%(promised)s من هذا السطر مخصصة لوجهة؛ لا يمكن إزالته حتى يُفرَّغ التعهّد.",
    "%(received)s has already arrived on this line; it cannot be removed.": "وصل %(received)s بالفعل على هذا السطر؛ لا يمكن إزالته.",

    # ---- the flow strip --------------------------------------------------
    "%(value)s booked to %(wo)s": "قُيّدت %(value)s على %(wo)s",
    "handled by %(name)s": "تابعه %(name)s",
    "no order yet": "لا يوجد أمر شراء بعد",
    "no receipt recorded": "لا يوجد استلام مسجّل",
    "no request linked": "لا يوجد طلب مرتبط",
    "no work order to book against": "لا يوجد أمر عمل تُقيَّد عليه",
    "not recorded": "غير مسجّل",
    "nothing received yet": "لم يستلم شيء بعد",
    "status says converted, but the order link is missing": "الحالة تقول مُحوَّل، لكن ارتباط الأمر مفقود",
    "waiting for the procurement officer": "بانتظار مسؤول المشتريات",

    # ---- the forms --------------------------------------------------------
    "Going to (work order)": "إلى (أمر العمل)",
    "Leave empty for general stock. The quantity of this line is split over the requests merged into it.": "اتركه فارغًا للمخزون العام. تُقسَّم كمية هذا السطر على الطلبات المدمجة فيه.",

    # ---- the models ------------------------------------------------------
    "A PO line item must reference a part.": "يجب أن يشير بند أمر الشراء إلى قطعة.",
    "Purchase request": "طلب شراء",
    "Purchase order": "أمر شراء",
    "PURCHASE REQUEST": "طلب شراء",
    "Partially received": "مستلم جزئيًا",
    "Partly converted to PO": "تم التحويل إلى أمر شراء",

    # ---- the views -------------------------------------------------------
    "%(sku)s: %(error)s": "%(sku)s: %(error)s",
    "%(sku)s: %(qty)s was entered for %(where)s, which has only %(left)s allocated.": "%(sku)s: أدخلت %(qty)s لـ%(where)s، والمخصص له %(left)s فقط.",
    "Allocated %(count)s purchase request(s) to %(po)s.": "خُصِّص %(count)s من طلبات الشراء لأمر %(po)s.",
    "Authorised by": "بموافقة",
    "Auto-fulfilled via PO %s": "صُرِف تلقائيًا عبر أمر الشراء %s",
    "Backorder PR created from shortage #%(shortage)s on WO-%(wo)s.": "أُنشئ طلب شراء للتأخير من نقص رقم %(shortage)s على أمر العمل %(wo)s.",
    "Booked against": "قُيِّد على",
    "Difference against the receipt": "الفرق مقارنة بالاستلام",
    "No shortage to backorder.": "لا يوجد نقص يمكن إنشاء طلب شراء للتأخير.",
    "Only a draft PO can be marked as sent.": "يمكن وضع علامة مُرسَل لأمر شراء مسودة فقط.",
    "PO %(po)s cancelled. %(n)d PR(s) released.": "أُلغي أمر الشراء %(po)s. أُفرج عن %(n)d من طلبات الشراء.",
    "PO %(po)s marked as sent.": "وُضعت علامة مُرسَل على أمر الشراء %(po)s.",
    "PO can only be cancelled from DRAFT or SENT status.": "لا يمكن إلغاء أمر الشراء إلا من حالة مسودة أو مُرسَل.",
    "Purchase Request #%(pk)s created (qty %(qty)s) for shortage #%(shortage)s.": "أُنشئ طلب شراء رقم %(pk)s (كمية %(qty)s) للنقص رقم %(shortage)s.",
    "Purchase request #%(pk)s asks for %(qty)s but this PO only orders %(open)s left.": "الطلب رقم %(pk)s يطلب %(qty)s وهذا الأمر يطلب %(open)s فقط.",
    "Purchase request #%(pk)s could not be allocated: %(error)s": "تعذّر تخصيص الطلب رقم %(pk)s: %(error)s",
    "Purchase request #%(pk)s is already fully allocated.": "الطلب رقم %(pk)s مخصص بالكامل بالفعل.",
    "Purchase request #%(pk)s is for a part that is not on this PO.": "الطلب رقم %(pk)s يخص قطعة ليست في هذا الأمر.",
    "Purchase request #%(pk)s is no longer pending.": "الطلب رقم %(pk)s لم يعد معلّقًا.",
    "Reorder created. New PO %(po)s is in Draft — review line items and send.": "أُنشئ إعادة الطلب. أمر الشراء الجديد %(po)s في حالة مسودة — راجع البنود وأرسله.",
    "Replacement procurement for tools now goes through the 'Issue to Tool Pool' flow on the inventory page.": "أصبح صرف أدوات الاستبدال يمر عبر إجراء «صرف إلى مجمع الأدوات» في صفحة المخزون.",
    "Shortage must be closed before creating a backorder PR.": "يجب إغلاق النقص قبل إنشاء طلب شراء للتأخير.",
    "The allocation was adjusted.": "عُدِّل التخصيص.",
    "The allocation was cancelled.": "أُلغي التخصيص.",
    "The outstanding quantity was moved.": "نُقلت الكمية المتبقية.",
    "The quantity of %(sku)s is not a number.": "كمية %(sku)s ليست رقمًا.",
    "The received quantity was transferred.": "نُقلت الكمية المستلمة.",
    "This PO is locked and cannot be changed.": "هذا الأمر مقفل ولا يمكن تغييره.",
    "This PO was marked as received but no stock was ever received. It has been reopened so you can receive it now.": "وُضعت علامة مستلم على هذا الأمر دون استلام أي مخزون. أُعيد فتحه لتستلمه الآن.",
    "This receipt has already been recorded — nothing was changed.": "هذا الاستلام مسجّل بالفعل — لم يتغيّر شيء.",
    "Unknown action.": "إجراء غير معروف.",
    "Use the Reorder button to reorder this PO.": "استخدم زر إعادة الطلب لإعادة طلب هذا الأمر.",
    "no order yet": "لا يوجد أمر شراء بعد",
    "no work order linked": "لا يوجد أمر عمل مرتبط",
    "not priced yet": "لم يُحدَّد سعره بعد",
    "not recorded": "غير مسجّل",
    "status says converted, but the order link is missing": "الحالة تقول مُحوَّل، لكن ارتباط الأمر مفقود",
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
        if msgid in TRANSLATIONS:
            value = TRANSLATIONS[msgid]
            used.add(msgid)
            block = re.sub(
                r'^msgstr ((?:"(?:[^"\\]|\\.)*"\s*)+)',
                'msgstr "%s"' % value.replace('\\', '\\\\').replace('"', '\\"'),
                block,
                flags=re.M,
            )
            # The fuzzy flag may share a line with other flags.
            block = re.sub(
                r'^#,\s*(.*\bfuzzy\b[^\n]*)\n',
                lambda m: "#, %s\n" % m.group(1).replace("fuzzy", "").replace(",,", ",").strip(", ").strip()
                if m.group(1).replace("fuzzy", "").replace(",,", ",").strip(", ").strip()
                else "",
                block,
                flags=re.M,
            )
            block = re.sub(r'^#\| msgid .*\n', "", block, flags=re.M)
        out.append(block)

    for msgid, value in TRANSLATIONS.items():
        if msgid in used:
            continue
        out.append(
            '\n#: added by the purchase-request lines work\n'
            'msgid "%s"\nmsgstr "%s"\n' % (
                msgid.replace('\\', '\\\\').replace('"', '\\"'),
                value.replace('\\', '\\\\').replace('"', '\\"'),
            )
        )
        used.add(msgid)

    po_path.write_text("\n\n".join(out), encoding="utf-8")
    print("translated: %d" % len(used))
    missing = sorted(set(TRANSLATIONS) - used)
    if missing:
        print("NOT FOUND (%d):" % len(missing))
        for key in missing:
            print("  -", repr(key))


if __name__ == "__main__":
    main()

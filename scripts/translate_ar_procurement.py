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
    # ---- the messages a person reads -----------------------------------
    "PO updated.": "تم تحديث أمر الشراء.",
    "Purchase request cancelled": "أُلغي طلب الشراء",
    "Purchase order cancelled — no further procurement": "أُلغي أمر الشراء — لا مشتريات أخرى",
    "Purchase order closed-short — remaining qty will not ship": "أُغلق أمر الشراء ناقصًا — الكمية المتبقية لن تُشحن",
    "A request for %(part)s (%(qty)s) is already open on this work order — nothing was added.": "يوجد بالفعل طلب لـ%(part)s (%(qty)s) على أمر العمل هذا — لم يُضَف شيء.",
    "This allocation already has received or issued quantity; transfer or reverse it instead of cancelling it.": "لهذا التخصيص كمية مستلمة أو مصروفة بالفعل؛ انقله أو اعكسه بدلًا من إلغائه.",
    "The failure mode does not belong to the chosen failure category.": "نوع العطل لا ينتمي إلى فئة العطل المختارة.",
    "The company logo was removed.": "أُزيل شعار الشركة.",
    "The company logo was updated.": "حُدِّث شعار الشركة.",
    "The logo must be an image (PNG, JPEG or WEBP).": "يجب أن يكون الشعار صورة (PNG أو JPEG أو WEBP).",
    "Choose a file to upload.": "اختر ملفًا للرفع.",
    "Please correct the errors below.": "يرجى تصحيح الأخطاء أدناه.",
    "Attachment (optional)": "مرفق (اختياري)",
    "Line note": "ملاحظة السطر",
    "Signature": "التوقيع",
    "Vendor invoice": "فاتورة المورّد",
    "Date on the vendor invoice. Mirrors PurchaseOrder.supplier_invoice_date.": "التاريخ على فاتورة المورّد. يقابل PurchaseOrder.supplier_invoice_date.",
    "Uploaded scan/photo of the vendor invoice PDF/image. Mirrors PurchaseOrder.invoice_attachment.": "مسح أو صورة لفاتورة المورّد (PDF أو صورة). يقابل PurchaseOrder.invoice_attachment.",
    "The machine the problem was found on": "الماكينة التي وُجدت فيها المشكلة",
    "The failure mode does not belong to the chosen failure category.": "نوع العطل لا ينتمي إلى فئة العطل المختارة.",
    "Operation": "العملية",
    "Observation": "الملاحظة",
    "Fair": "مقبولة",
    "datetime": "التاريخ والوقت",
    "Quantity to issue": "الكمية المراد صرفها",
    "Return condition": "حالة الإرجاع",
    "Mark as repaired": "ضع علامة مُصلَّح",
    "Marked as repaired.": "وُضعت علامة مُصلَّح.",
    "Repair cost is required to mark as repaired.": "تكلفة الإصلاح مطلوبة لوضع علامة مُصلَّح.",
    "Required when marking as repaired.": "مطلوب عند وضع علامة مُصلَّح.",
    "Required when condition is damaged.": "مطلوب عندما تكون الحالة تالفة.",
    "Required if you choose Damaged. Min 15 characters.": "مطلوب إذا اخترت «تالفة». 15 حرفًا على الأقل.",
    "Damage reason": "سبب التلف",
    "Damage reason must be at least 15 characters.": "سبب التلف يجب أن يكون 15 حرفًا على الأقل.",
    "Damage reason is required when returning damaged.": "سبب التلف مطلوب عند الإرجاع تالفًا.",
    "Tool damaged / archived": "الأداة تالفة / مؤرشفة",
    "Write off": "شطب",
    "Written off. Tool marked inactive.": "شُطبت الأداة وعُلِّمت كغير نشطة.",
    "Marked as returned from vendor.": "وُضعت علامة مُرجَع من المورّد.",
    "Returned as damaged. Damage report opened. Manager will review.": "أُرجع تالفًا. فُتح تقرير تلف. سيراجعه المدير.",
    "Returned %(tool)s.": "أُرجعت %(tool)s.",
    "Issued %(qty)s. Inventory %(before)s → %(after)s. Tool pool: %(numbers)s.": "صُرفت %(qty)s. المخزون %(before)s ← %(after)s. مجمع الأدوات: %(numbers)s.",
    "Assigned %(tool)s to %(user)s.": "أُسندت %(tool)s إلى %(user)s.",
    "You cannot return this assignment.": "لا يمكن إرجاع هذا الإسناد.",
    "This report is already resolved.": "هذا التقرير مُغلق بالفعل.",
    "Only open reports can be repaired.": "لا يمكن إصلاح سوى التقارير المفتوحة.",
    "Only open reports can be written off.": "لا يمكن شطب سوى التقارير المفتوحة.",
    "Tool is inactive.": "الأداة غير نشطة.",
    "Tool already has an open assignment.": "للأداة إسناد مفتوح بالفعل.",
    "Assignment is already closed.": "الإسناد مغلق بالفعل.",
    "Return time cannot be before checkout time.": "وقت الإرجاع لا يمكن أن يسبق وقت الصرف.",
    "Cannot set condition_in without return_at.": "لا يمكن ضبط حالة الإرجاع دون وقت الإرجاع.",
    "Select a site to adjust.": "اختر موقعًا للتعديل.",
    "Number of physical units to create in the tool pool.": "عدد القطع المادية المراد إنشاؤها في مجمع الأدوات.",
    "Person who will hold the tool.": "الشخص الذي سيمسك الأداة.",
    "Where the tool will be used.": "أين ستُستخدم الأداة.",
    "Condition of the tool when it leaves the pool.": "حالة الأداة عند مغادرتها المجمع.",
    "New quantity cannot be negative.": "الكمية الجديدة لا يمكن أن تكون سالبة.",
    "New quantity must be a number.": "الكمية الجديدة يجب أن تكون رقمًا.",
    "Insufficient stock: %(have)s available, %(need)s requested.": "المخزون غير كافٍ: المتاح %(have)s والمطلوب %(need)s.",
    "No inventory record for this part at this site.": "لا يوجد سجل مخزون لهذه القطعة في هذا الموقع.",
    "No site configured.": "لم يُضبط أي موقع.",
    "Only reusable-tool parts can be issued to the tool pool.": "لا يمكن صرف سوى قطع الأدوات القابلة لإعادة الاستخدام إلى مجمع الأدوات.",
    "Tool is not available (current status: %(status)s).": "الأداة غير متاحة (الحالة الحالية: %(status)s).",
    "Repair cost cannot be negative.": "تكلفة الإصلاح لا يمكن أن تكون سالبة.",
    "Return condition is required.": "حالة الإرجاع مطلوبة.",
    "Optional details — what, where, when.": "تفاصيل اختيارية — ماذا، أين، متى.",
    "Optional single attachment (image, video, audio, or PDF).": "مرفق واحد اختياري (صورة أو فيديو أو صوت أو PDF).",
    "Short summary (e.g. 'Oil leak near pump.')": "ملخص قصير (مثال: «تسريب زيت قرب المضخة»)",
    "A file could not be saved (%(error)s); the issue was reported without it.": "تعذّر حفظ ملف (%(error)s)؛ سُجّلت المشكلة بدونه.",
    "Only %(limit)d files can be attached to an issue; the rest were skipped.": "يمكن إرفاق %(limit)d ملف فقط بالمشكلة؛ تُخطّى البقية.",
    "Already saved — this decision was recorded earlier.": "محفوظ مسبقًا — سُجّل هذا القرار في وقت سابق.",
    "Adjustment failed. Please try again or contact an administrator.": "فشل التعديل. أعد المحاولة أو تواصل مع المسؤول.",
    "Adjusted %(name)s from %(old)s to %(new)s.": "عُدّل %(name)s من %(old)s إلى %(new)s.",
    "Could not regenerate: %s": "تعذّر إعادة التوليد: %s",
    "Generated %(n)d occurrence(s) for today.": "تم توليد %(n)d إيقاع لليوم.",
    "Today's occurrences are already up to date.": "إيقاعات اليوم محدثة بالفعل.",
    "PM %(tmpl)s already has an open execution from %(when)s (PM #%(pk)d). Review or reject it before spawning a new one.": "الصيانة الوقائية %(tmpl)s لديها تنفيذ مفتوح منذ %(when)s (رقم %(pk)d). راجعه أو ارفضه قبل توليد جديد.",
    "Blocked by emergency WO-%(num)s (machine %(machine)s). Finish that WO first, then start this one.": "موقوفة بسبب أمر العمل الطارئ %(num)s (الماكينة %(machine)s). أنهِ ذلك الأمر أولًا ثم ابدأ هذا.",
    "Source WO-%(number)s no longer blocking (status: %(status)s) — auto-pause released.": "أمر العمل %(number)s لم يعد مانعًا (الحالة: %(status)s) — فُك الإيقاف التلقائي.",
    "Emergency review recorded (decision: %(d)s). Inventory and cost are unchanged.": "سُجّلت مراجعة الطوارئ (القرار: %(d)s). لم يتغيّر المخزون ولا التكلفة.",
    "This line was not emergency auto-issued.": "هذا السطر لم يُصرف تلقائيًا كحالة طوارئ.",
    "Leave empty for general stock. The quantity of this line is split over the requests merged into it and the rest.": "اتركه فارغًا للمخزون العام. تُقسَّم كمية هذا السطر على الطلبات المدمجة فيه والباقي للمخزون العام.",
    "When the manager withdrew this line from the request.": ".When سحب المدير هذا السطر من الطلب",
    "auto-released on WO closure (legacy reserve)": "أُفرج عنه تلقائيًا عند إغلاق أمر العمل (حجز قديم)",
    "Auto-released on WO closure (legacy reserve)": "أُفرج عنه تلقائيًا عند إغلاق أمر العمل (حجز قديم)",
    "Auto-released: source line fully issued (issued_qty >= approved_qty)": "أُفرج عنه تلقائيًا: صُرف سطر المصدر بالكامل",
    "Supplier (vendor) handling the repair. Nullable for legacy EROs created before this field was added — see `vendor_name` for the immutable snapshot. New EROs should always set this FK.": "المورّد الذي يتولى الإصلاح. يُترك فارغًا لطلبات الإصلاح القديمة — انظر `vendor_name` للنسخة الثابتة.",
    "Timestamp the part physically came back from the vendor. Drives the ERO repair timeline; status is RETURNED at this point.": "الوقت الذي عادت فيه القطعة فعليًا من المورّد. يقود الخط الزمني لإصلاح طلب الإصلاح.",
    "Timestamp the vendor reported a diagnosis back (after sending, before actual repair). Drives the ERO repair timeline.": "الوقت الذي أبلغ فيه المورّد عن التشخيص (بعد الإرسال وقبل الإصلاح الفعلي). يقود الخط الزمني للإصلاح.",
    "Immutable audit snapshot of the vendor name at the time the ERO was sent. Kept even when `supplier` is renamed or deleted.": "نسخة تدقيق ثابتة من اسم المورّد وقت إرسال طلب الإصلاح. تُحفظ حتى لو أُعيدت تسمية المورّد أو حُذف.",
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

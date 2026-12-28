# -*- coding: utf-8 -*-
"""The Arabic for the strings the interface still shows in English.

Every entry is a msgid as it appears in the source. The script writes
the translation into locale/ar/LC_MESSAGES/django.po, and clears the
"fuzzy" mark — a fuzzy entry is a guess that Django ignores, which is
why the interface fell back to English.
"""
import json
import pathlib
import re

TRANSLATIONS = {
    # ---- the shell ------------------------------------------------------
    "Skip to content": "تخطَّ إلى المحتوى",
    "Company": "الشركة",
    "Logo and name": "الشعار والاسم",
    "Company logo": "شعار الشركة",
    "Company logo and name": "شعار الشركة واسمها",
    "The mark": "العلامة",
    "The browser icon": "أيقونة المتصفح",
    "The sidebar, on every page": "الشريط الجانبي، في كل صفحة",
    "The sign-in page": "صفحة تسجيل الدخول",
    "Where it is used": "أين يُستخدم",
    "This is the logo that was uploaded; it is used on the purchase orders and requests, in the sidebar, on the sign-in page and as the browser icon.": "هذا هو الشعار الذي تم رفعه؛ يُستخدم في أوامر الشراء وطلبات الشراء، وفي الشريط الجانبي وفي المستندات المطبوعة.",
    "This is the logo that came with the system. Uploading a file replaces it everywhere, without a deployment.": "هذا هو الشعار الذي جاء مع النظام. رفع ملف يستبدله في كل مكان، دون تغيير الاسم.",
    "Remove the uploaded logo": "أزل الشعار المرفوع",
    "Replace it": "استبدله",
    "Upload the logo": "ارفع الشعار",
    "No logo is set.": "لا يوجد شعار محدد.",
    "Your session has expired. Please sign in again.": "انتهت صلاحية جلستك. يرجى تسجيل الدخول مرة أخرى.",
    "The server did not answer as expected. Nothing was saved.": "لم يستجب الخادم كما هو متوقع. لم يُحفظ شيء.",
    "The issue could not be saved. Please correct the highlighted fields.": "تعذّر حفظ المشكلة. يرجى تصحيح الحقول المميّزة.",
    "File": "ملف",

    # ---- purchasing ------------------------------------------------------
    "Parts needed": "القطع المطلوبة",
    "One request can carry several parts — add a line for each.": "طلب واحد يمكن أن يحمل عدة قطع — أضف سطرًا لكل قطعة.",
    "Edit purchase request": "تعديل طلب الشراء",
    "✎ Edit request": "✎ تعديل الطلب",
    "← Back to the request": "← رجوع إلى الطلب",
    "Change what this request asks for. A line that is already on a purchase order cannot go below what was ordered, and cannot be removed.": "غيّر ما يطلبه هذا الطلب. لا يمكن أن ينزل سطر موجود بالفعل في أمر شراء عن الكمية التي طُلبت، ولا يمكن إزالته.",
    "Reason (optional, recorded in the audit trail)": "السبب (اختياري، يُسجَّل في سجل التدقيق)",
    "Why the request changed": "لماذا تغيّر الطلب",
    "Request updated.": "تم تحديث طلب الشراء.",
    "Purchase request cancelled.": "تم إلغاء طلب الشراء.",
    "This request asks for nothing.": "هذا الطلب لا يطلب شيئًا.",
    "This request is finished and cannot be edited.": "هذا الطلب منتهٍ ولا يمكن تعديله.",
    "Cancel request": "إلغاء الطلب",
    "Requested items": "العناصر المطلوبة",
    "Stage": "المرحلة",
    "For": "لأجل",
    "Going to": "إلى",
    "Supply update": "تحديث التوريد",
    "Prices": "الأسعار",
    "Qty asked": "الكمية المطلوبة",
    "Not ordered yet": "لم يُطلب بعد",
    "Partly ordered": "مطلوب جزئيًا",
    "Partly received": "مستلم جزئيًا",
    "Allocations": "التخصيصات",
    "ordered": "مطلوب",
    "allocated": "مخصص",
    "received": "مستلم",
    "issued": "صُدِر",
    "outstanding": "متبقٍ",
    "committed": "ملتزم",
    "General stock": "المخزون العام",
    "Change this allocation": "غيّر هذا التخصيص",
    "Change the quantity": "غيّر الكمية",
    "Move what has not arrived": "انقل ما لم يصل بعد",
    "Move what has arrived": "انقل ما وصل",
    "Units received in good condition for this destination.": "الوحدات المستلمة بحالة جيدة لهذا الوجهة.",
    "SKU / Code": "الرمز / الكود",
    "In Stock": "في المخزون",
    "In stock": "في المخزون",
    "Negotiated Unit Price": "سعر الوحدة المتفاوض عليه",
    "No line items on this PO.": "لا توجد بنود في هذا الأمر.",
    "Save Changes": "احفظ التغييرات",
    "Allocate a request": "خصّص طلبًا",
    "Allocate the selected requests": "خصّص الطلبات المحددة",
    "A request can only be allocated when its part is on this order and the quantity fits the quantity still ordered. Allocating says where the quantity of this order is meant to go, so the receipt and the cost follow it.": "لا يمكن تخصيص طلب إلا إذا كانت قطعته في هذا الأمر والكمية مناسبة للمتبقي.",
    "No pending request matches the parts on this order.": "لا يوجد طلب معلّق يطابق قطع هذا الأمر.",
    "No purchase request is linked to this order. Link one from the actions below.": "لا يوجد طلب شراء مرتبط بهذا الأمر. اربط واحدًا من الإجراءات أدناه.",
    "Linked requests": "الطلبات المرتبطة",
    "Link purchase requests": "اربط طلبات الشراء",
    "Purchase requests for this order": "طلبات الشراء لهذا الأمر",
    "Link": "اربط",
    "✉ Mark as sent": "✉ ضع علامة مُرسَل",
    "✎ Edit": "✎ تعديل",
    "✗ Cancel": "✗ إلغاء",
    "Purchase orders": "أوامر الشراء",
    "Purchase requests": "طلبات الشراء",
    "By supplier": "حسب المورّد",
    "Awaiting an order": "بانتظار أمر شراء",
    "Awaiting delivery": "بانتظار التوريد",
    "Invoiced": "مُ-factored",
    "Cost booked": "التكلفة المقيّدة",
    "Download PDF": "نزّل PDF",
    "View PDF": "اعرض PDF",
    "Download": "نزّل",
    "Ordered value": "القيمة المطلوبة",
    "Received value": "القيمة المستلمة",
    "Actual unit price": "سعر الوحدة الفعلي",
    "as above": "كما سبق",
    "Still ordered": "ما زال مطلوبًا",
    "Good quantity": "الكمية السليمة",
    "Damaged quantity": "الكمية التالفة",
    "Rejected quantity": "الكمية المرفوضة",
    "Add a line": "أضف سطرًا",
    "Edit the order": "تعديل الأمر",
    "Remove this line": "أزل هذا السطر",
    "Cancelling will release any linked Purchase Requests back to": "الإلغاء يعيد أي طلبات شراء مرتبطة إلى",
    "so they can be re-issued against a different PO.": "حتى يمكن إصدارها من جديد على أمر شراء آخر.",
    "link missing": "الارتباط مفقود",
    "current": "الحالي",
    "waiting": "قيد الانتظار",
    "none": "لا شيء",
    "Reorder": "أعد الطلب",
    "cancel": "إلغاء",
    "Pending status": "الحالة المعلّقة",
    "Cancellation reason": "سبب الإلغاء",
    "Confirm Cancel": "أكّد الإلغاء",
    "Material (issued)": "المواد (صُدِرت)",
    "Total committed": "إجمالي الالتزام",
    "Reconciliation": "المطابقة",
    "Reconciliation clean": "المطابقة سليمة",
    "No stale reservations, no outstanding shortages.": "لا حجوزات قديمة، ولا نقص معلّق.",
    "Cost reconciliation": "مطابقة التكلفة",
    "Stock received": "المخزون المستلم",
    "Shortage qty": "كمية النقص",
    "Create Purchase Request": "أنشئ طلب شراء",
    "Manager / procurement can create the backorder PR": "المدير / المشتريات يمكنه إنشاء طلب الشراء للتأخير",
    "Closed shortage with shortfall that has no Purchase Request yet. Buy, transfer, or pick an alternative — the manager decides.": "نقص مغلق به فارق ليس له طلب شراء بعد. اشترِ، أو انقل، أو اختر بديلًا.",
    "Search parts": "ابحث في القطع",
    "parts": "قطعة",
    "part(s)": "قطعة",
    "Avail": "متاح",

    # ---- the tool pool ---------------------------------------------------
    "Tools dashboard": "لوحة الأدوات",
    "Tools Dashboard": "لوحة الأدوات",
    "Tool Pool": "مجمع الأدوات",
    "Reusable tool pool — assignment, damage, and value at a glance.": "مجمع الأدوات القابلة لإعادة الاستخدام — الإسناد والتلف والقيمة في لمحة.",
    "Every reusable tool in the pool. Click a row to see its full history.": "كل أداة قابلة لإعادة الاستخدام في المجمع. اضغط الصف لترى سجلها كاملًا.",
    "Available tools you can take, and tools you currently have.": "الأدوات المتاحة التي تأخذها، والأدوات التي لديك الآن.",
    "Ask your manager to issue tools to the pool.": "اطلب من مديرك صرف الأدوات إلى المجمع.",
    "Search in tools": "ابحث في الأدوات",
    "No tools match your search.": "لا أداة تطابق بحثك.",
    "No tools available right now.": "لا توجد أدوات متاحة الآن.",
    "No tools are currently checked out.": "لا توجد أدوات مسحوبة الآن.",
    "Tools in pool": "أدوات المجمع",
    "Take this tool": "خذ هذه الأداة",
    "Assign to…": "أسند إلى…",
    "You are assigning this tool to yourself.": "أنت تُسند هذه الأداة إلى نفسك.",
    "Choose the operator who will hold this tool.": "اختر المشغّل الذي سيمسك هذه الأداة.",
    "You are about to take this tool. Make sure you will actually use it — once you take it, your name appears as the holder on the dashboard until you return it.": "أنت على وشك أخذ هذه الأداة. تأكد أنك ستستخدمها فعلًا — فور أخذها يظهر اسمك عليها.",
    "Self-assign reminder": "تذكير بالإسناد الذاتي",
    "Currently held by": "حاليًا في حيازة",
    "Out at": "خارج منذ",
    "Who": "من",
    "You": "أنت",
    "Where": "أين",
    "The machine where this tool will be used.": "الماكينة التي ستُستخدم فيها هذه الأداة.",
    "Condition of the tool when it leaves the pool.": "حالة الأداة عند مغادرتها المجمع.",
    "Condition out": "الحالة عند الصرف",
    "Condition in": "الحالة عند الإرجاع",
    "Optional. Why is this tool being issued? Anything the operator should know?": "اختياري. لماذا تُصرَف هذه الأداة؟ أي شيء يجب أن يعرفه المشغّل؟",
    "Item type": "نوع العنصر",
    "Spare Part": "قطعة غيار",
    "Reusable Tool": "أداة قابلة لإعادة الاستخدام",
    "Stock levels & cost": "حدود المخزون والتكلفة",
    "Create part": "أنشئ قطعة",
    "Behavior flags": "رايات السلوك",
    "How this item is managed in the system. You can change this later if needed.": "كيف يُدار هذا العنصر في النظام. يمكنك تغيير ذلك لاحقًا إن أردت.",
    "Normal inventory item. Stock decreases when issued.": "عنصر مخزون عادي. ينقص المخزون عند الصرف.",
    "Drawn from stock as operators use it (oil, grease, tape).": "يُسحَب من المخزون مع استخدام المشغّلين له (زيت، شحم، شريط).",
    "Physical units tracked in the tool pool (knife punches, dies).": "وحدات مادية تُتابَع في مجمع الأدوات (ك Medi punches، قوالب).",
    "Parts supplier: sells spare parts. Repair vendor: fixes damaged parts. Mutual exclusive — create one of the two.": "مورّد قطع: يبيع قطع الغيار. مورّد إصلاح: يصلح القطع التالفة. أحدهما أو الآخر — أنشئ واحدًا منهما.",
    "In Use": "قيد الاستخدام",
    "Out of Service": "خارج الخدمة",
    "Written Off": "مشطب",
    "damaged or written off": "تالفة أو مشطوبة",
    "ready to issue": "جاهزة للصرف",
    "currently assigned": "مسندة حاليًا",
    "Total Tool Value": "إجمالي قيمة الأدوات",
    "open assignment(s)": "إسناد مفتوح",
    "No reusable tools in the pool yet.": "لا توجد أدوات قابلة لإعادة الاستخدام في المجمع بعد.",
    "Issue to Tool Pool": "صرف إلى مجمع الأدوات",
    "Issue from inventory": "صرف من المخزون",
    "Open damage reports": "تقارير تلف مفتوحة",
    "No open damage reports. Tools are healthy.": "لا تقارير تلف مفتوحة. الأدوات سليمة.",
    "Recent damage activity": "نشاط التلف الأخير",
    "Repaired": "مُصلّحة",
    "No damage reports yet.": "لا تقارير تلف بعد.",
    "Resolve damage": "عالج التلف",
    "No damage reports.": "لا تقارير تلف.",
    "View history": "اعرض السجل",
    "Tool context": "سياق الأداة",
    "Number": "الرقم",
    "Issued to pool": "صُرفت إلى المجمع",
    "Acquisition cost": "تكلفة الاقتناء",
    "sum of acquisition cost": "مجموع تكاليف الاقتناء",
    "Total checkouts": "إجمالي عمليات الصرف",
    "Damage reports": "تقارير التلف",
    "Last checkout": "آخر صرف",
    "Open full history": "افتح السجل الكامل",
    "Repair cost": "تكلفة الإصلاح",
    "Resolve": "عالج",
    "Holder": "الحائز",
    "Recent movements": "الحركات الأخيرة",
    "Assignment history": "سجل الإسناد",
    "No assignments yet.": "لا إسنادات بعد.",
    "On hand": "المتاح",
    "On order": "مطلوب",
    "Stock is on order — will auto-issue when received": "المخزون مطلوب — سيُصرف تلقائيًا عند استلامه",
    "Stock-in": "إدخال مخزون",
    "Print QR Label": "اطبع ملصق QR",
    "(opens in new tab)": "(يفتح في تبويب جديد)",
    "Search SKU or name": "ابحث بالرمز أو الاسم",
    "Reusable Tools only": "الأدوات القابلة لإعادة الاستخدام فقط",
    "Restore": "استعد",
    "On-time %%": "نسبة الالتزام بالموعد %%",
    "Out at": "خارج منذ",
    "· on shelf:": "· على الرف:",
    "free:": "متاح:",
    "free": "متاح",
    "shown": "معروض",
    "done": "منجز",
    "outstanding": "متبقٍ",
    "current": "الحالي",
    "waiting": "قيد الانتظار",
    "In": "في",
    "characters.": "حرفًا.",
    "result(s)": "نتيجة",
    "last 10 resolved reports": "آخر 10 تقارير مُغلقة",
    " or ": " أو ",
    ".": ".",

    # ---- the company page, the quick log, the preventive pages -----------
    "Quick Log is a permanent history entry. It does not create an Issue, Work Order, or PM task.": "السجل السريع مُدخل تاريخ دائم. لا ينشئ مشكلة ولا أمر عمل ولا مهمة صيانة وقائية.",
    "Optional note (e.g. 'before repair' or 'after repair')": "ملاحظة اختيارية (مثال: «قبل الإصلاح» أو «بعد الإصلاح»)",
    "Behavior flags": "رايات السلوك",
    "Approved PMs in selected window": "الصيانة الوقائية المعتمدة في النافذة المحددة",
    "(scheduled — occurrence not generated yet)": "(مجدولة — لم تُولَّد بعد)",
    "Refresh today's occurrences": "حدّثInclusive occurrences اليوم",
    "Today's occurrences were just generated. If you just created a new plan, click": "تم توليد إيقاعات اليوم الآن. إذا أنشأت خطة للتو، اضغط",
    "on its detail page to spawn an occurrence immediately.": "في صفحتها التفصيلية لتوليد إيقاع فورًا.",
    "Past grace period, not started": "تجاوز مهلة السماح ولم يبدأ",
    "Pending today": "معلّقة اليوم",
    "Open occurrences scheduled for today": "الإيقاعات المفتوحة المجدولة اليوم",
    "Completed (last 30 days)": "المكتملة (آخر 30 يومًا)",
    "Completed": "مكتملة",
    "Technician's checklist": "قائمة فحص الفني",
    "Complete Maintenance": "أكمل الصيانة",
    "Resubmit for review": "أعد للإرسال للمراجعة",
    "View:": "اعرض:",
    "No logs yet.": "لا سجلات بعد.",
    "Recent activity": "النشاط الأخير",
    "No timeline events yet.": "لا أحداث في الخط الزمني بعد.",
    "Repair Timeline": "الخط الزمني للإصلاح",
    "Repair Photos": "صور الإصلاح",
    "Rejection reason": "سبب الرفض",
    "+ New repair vendor": "+ مورّد إصلاح جديد",
    "Mark returned": "ضع علامة مُرجَع",
    "File": "ملف",
    "Minimum": "الحد الأدنى",
    "Restore": "استعد",
    # ---- the last few ---------------------------------------------------
    "On-time %": "نسبة الالتزام بالموعد %",
    "Supplier code": "رمز المورّد",
    "Period": "الفترة",
    "The purchase order and the purchase request (the printed documents)": "أمر الشراء وطلب الشراء (المستندات المطبوعة)",
    "This machine has no components of its own — leave this empty.": "لهذه الماكينة لا مكونات خاصة بها — اتركه فارغًا.",
    "The component list could not be loaded. Leave this empty and report the issue against the machine.": "تعذّر تحميل قائمة المكونات. اتركها فارغة واذكر المشكلة على الماكينة.",
    "View all tools": "اعرض كل الأدوات",
    "OOS": "خارج الخدمة",
    "Parts supplier: sells spare parts. Repair vendor: fixes damaged parts. Mutual exclusive — create two Supplier records if a vendor does both.": "مورّد قطع: يبيع قطع الغيار. مورّد إصلاح: يصلح القطع التالفة. أحدهما أو الآخر — أنشئ سجلَّي مورّد إذا كان المورّد يقوم بالاثنين.",
    "(legacy)": "(قديم)",
    "legacy": "قديم",
    "Damage": "التلف",
    "Change the quantity of a line, or take a line off the order. A line that has already arrived, or that is promised to a work order or a request, cannot go below it — change the promise first.": "غيّر كمية سطر، أو أزل سطرًا من الأمر. لا يمكن أن ينزل السطر الذي وصل بالفعل، أو الذي مُنع لامر عمل أو طلب شراء، عن هذه الكمية — غيّر التعهّد أولًا.",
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
            # Replace the msgstr, and drop the fuzzy mark: a fuzzy entry
            # is a guess, and Django ignores it.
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
    # A string the catalogue has never seen is added at the end.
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

    unused = sorted(set(TRANSLATIONS) - used)
    print("translated: %d" % len(used))
    if unused:
        print("NOT FOUND in the catalogue (%d):" % len(unused))
        for key in unused:
            print("  -", repr(key))


if __name__ == "__main__":
    main()

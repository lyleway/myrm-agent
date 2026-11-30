"""AppleScript sources of the macOS AX snapshot and invoke.

[INPUT]
- dref.types::INTERACTIVE_AX_ROLES (POS: role strings an AX element is interactive under)

[OUTPUT]
- _AX_SNAPSHOT_SCRIPT, _build_ax_snapshot_script: AX tree capture script (whole app, query, role filter)
- _AX_INVOKE_SCRIPT, _build_ax_invoke_script: AX element action script; it acts only on the element its identity arguments name
- _MAX_ELEMENTS, _SNAPSHOT_ROLE_FILTER: capture cap and the roles a snapshot keeps
- _build_app_selector, _TARGET_APP_BUNDLE_IDS: how a script finds its target application process
- _applescript_literal: a caller-supplied string as an AppleScript string literal that cannot end itself early
- _ESCAPE_HANDLERS, _META_LINE_HANDLER: the handlers that make a text read from the screen one delimiter-free output field
- _ELEMENT_HANDLERS: how an element's role, name and value are read and compared, shared by the snapshot and the invoke

[POS]
The osascript text the capture and invoke modules run; nothing here executes a process.
"""

from __future__ import annotations

from myrm_agent_harness.toolkits.computer_use.dref.types import INTERACTIVE_AX_ROLES

_MAX_ELEMENTS = 500

# System Events reports AX-prefixed and human-readable role strings depending on macOS version.
_SNAPSHOT_ROLE_FILTER: tuple[str, ...] = tuple(
    sorted(
        set(INTERACTIVE_AX_ROLES)
        | {
            "button",
            "checkbox",
            "combo box",
            "pop up button",
            "radio button",
            "slider",
            "tab group",
            "text field",
            "text area",
            "static text",
            "menu item",
            "link",
        },
        key=str.lower,
    )
)

_SNAPSHOT_ALWAYS_EMIT_ROLES: tuple[str, ...] = tuple(
    sorted(
        {
            "AXButton",
            "AXCheckBox",
            "AXTextField",
            "AXTextArea",
            "AXPopUpButton",
            "AXRadioButton",
            "Button",
            "CheckBox",
            "EditControl",
            "RadioButtonControl",
            "button",
            "checkbox",
            "text field",
            "text area",
            "pop up button",
            "radio button",
        },
        key=str.lower,
    )
)


def _applescript_string_list(values: tuple[str, ...]) -> str:
    return ", ".join(f'"{value}"' for value in values)


def _applescript_literal(value: str) -> str:
    """``value`` as an AppleScript string literal that evaluates back to exactly ``value``.

    A script is source text, so a quote left raw in a caller-supplied string would end the literal early and what
    follows would run as code, and a raw backslash would escape the closing quote or the escape added for a quote.
    Those two are all a literal needs escaped: line breaks and tabs are legal inside one.
    """
    return '"' + value.replace("\\", "\\\\").replace('"', '\\"') + '"'


_TARGET_APP_BUNDLE_IDS: dict[str, str] = {
    "TextEdit": "com.apple.TextEdit",
}


def _build_app_selector(target_app: str | None) -> str:
    if not target_app:
        return "set targetApp to first application process whose frontmost is true"
    bundle_id = _TARGET_APP_BUNDLE_IDS.get(target_app)
    if bundle_id:
        return f'set targetApp to first application process whose bundle identifier is "{bundle_id}"'
    name = _applescript_literal(target_app)
    # Exact name first; contains fallback so short names like "Excel" match "Microsoft Excel".
    # AppleScript's `whose A or B` does not guarantee exact-priority, so use try/on error.
    return (
        "try\n"
        f"    set targetApp to first application process whose name is {name}\n"
        "on error\n"
        f"    set targetApp to first application process whose name contains {name}\n"
        "end try"
    )


# A snapshot is lines of `|||`-separated fields, so a text read from the screen may carry neither the field delimiter
# nor a line break: `|` becomes `/`, which leaves no `|||` inside a field, and line breaks become spaces. Everything
# else, a backslash included, passes through. `replaceText` splits and joins on the text item delimiters, which is
# linear in the length of the text where rebuilding it character by character is not.
_ESCAPE_HANDLERS = """on escapeText(t)
    if t is missing value then return ""
    set s to t as string
    set s to my replaceText(s, "|", "/")
    set s to my replaceText(s, linefeed, " ")
    set s to my replaceText(s, return, " ")
    return s
end escapeText

on replaceText(sourceText, oldText, newText)
    set AppleScript's text item delimiters to oldText
    set parts to text items of sourceText
    set AppleScript's text item delimiters to newText
    set resultText to parts as string
    set AppleScript's text item delimiters to ""
    return resultText
end replaceText"""

# The first output line names the application. Its application name, window title and bundle id are supplied by the
# process, the open page or the open document, so they are escaped like an element's name; the pid is a number.
_META_LINE_HANDLER = """on metaLine(appName, winTitle, bundleId, appPid)
    return (my escapeText(appName)) & "|||META|||" & (my escapeText(winTitle)) & "|||" & (my escapeText(bundleId)) & "|||" & appPid
end metaLine"""

# What an element is: the snapshot reads its fields with `elementFields` and the invoke reads them again with the same
# handler, so the two cannot disagree about what an element is called. `isSameElement` is the one comparison of the
# invoke: a row of the snapshot names an element by its role and its name, or its value when it has no name
# (`ElementRef.name`), and a case difference is a different name (AppleScript ignores case unless told not to).
_ELEMENT_HANDLERS = """on elementFields(elem, elemRole)
    tell application "System Events"
        -- macOS reports a password field with role AXTextField; only its subrole identifies it. Resolve the secure
        -- role *before* reading anything, so the secret is never read out of the accessibility tree at all.
        set reportRole to elemRole
        try
            if (subrole of elem) is "AXSecureTextField" then set reportRole to "AXSecureTextField"
        end try
        set elemName to ""
        set elemValue to ""
        try
            set elemName to name of elem
        end try
        if reportRole is not "AXSecureTextField" then
            try
                set elemValue to value of elem
            end try
        end if
    end tell
    if elemName is missing value then set elemName to ""
    if elemValue is missing value then set elemValue to ""
    return {reportRole, elemName, elemValue}
end elementFields

on isSameElement(elemFieldList, expectedRole, expectedName)
    set liveName to my escapeText(item 2 of elemFieldList)
    if liveName is "" then set liveName to my escapeText(item 3 of elemFieldList)
    considering case
        return (item 1 of elemFieldList) is expectedRole and liveName is expectedName
    end considering
end isSameElement"""


def _build_ax_snapshot_script(
    *, target_app: str | None = None, query: str | None = None, role: str | None = None
) -> str:
    role_filter = _applescript_string_list(_SNAPSHOT_ROLE_FILTER)
    always_emit_roles = _applescript_string_list(_SNAPSHOT_ALWAYS_EMIT_ROLES)
    app_selector = _build_app_selector(target_app)
    query_literal = _applescript_literal((query or "").lower().strip())
    role_literal = _applescript_literal((role or "").lower().strip())
    return f"""
{_ESCAPE_HANDLERS}

{_META_LINE_HANDLER}

{_ELEMENT_HANDLERS}

tell application "System Events"
    {app_selector}
    try
        if value of attribute "AXMinimized" of window 1 of targetApp is true then
            set value of attribute "AXMinimized" of window 1 of targetApp to false
            delay 0.05
        end if
    end try
    set appName to name of targetApp
    set bundleId to ""
    try
        set bundleId to bundle identifier of targetApp
    end try
    set appPid to unix id of targetApp
    set winTitle to ""
    try
        set winTitle to name of window 1 of targetApp
    end try

    set outputLines to {{}}
    set end of outputLines to my metaLine(appName, winTitle, bundleId, appPid)

    set uiElements to {{}}
    try
        set uiElements to entire contents of window 1 of targetApp
    on error errMsg
        if errMsg contains "assistive access" or errMsg contains "辅助访问" then
            set end of outputLines to "AX_PERMISSION_ERROR|||" & errMsg
            set AppleScript's text item delimiters to linefeed
            return outputLines as string
        end if
    end try
    try
        set maxElements to count of uiElements
        set targetQuery to {query_literal}
        set targetRole to {role_literal}
        if targetQuery is "" and targetRole is "" then
            if maxElements > {_MAX_ELEMENTS} then set maxElements to {_MAX_ELEMENTS}
        end if
        set collectedCount to 0
        repeat with i from 1 to maxElements
            set elem to item i of uiElements
            try
                set elemRole to role of elem
                if elemRole is in {{{role_filter}}} then
                    set elemFieldList to my elementFields(elem, elemRole)
                    set reportRole to item 1 of elemFieldList
                    set elemName to item 2 of elemFieldList
                    set elemValue to item 3 of elemFieldList

                    set matchQuery to true
                    if targetQuery is not "" then
                        set lowerName to (elemName as text)
                        set lowerVal to (elemValue as text)
                        if (lowerName does not contain targetQuery) and (lowerVal does not contain targetQuery) then
                            set matchQuery to false
                        end if
                    end if

                    set matchRole to true
                    if targetRole is not "" then
                        set lowerRole to (elemRole as text)
                        if lowerRole does not contain targetRole then
                            set matchRole to false
                        end if
                    end if

                    if matchQuery and matchRole then
                        if elemName is not "" or elemValue is not "" or elemRole is in {{{always_emit_roles}}} then
                            set safeName to my escapeText(elemName)
                            set safeValue to my escapeText(elemValue)
                            set elemPos to position of elem
                            set elemSize to size of elem
                            set end of outputLines to ((i as text) & "|||" & reportRole & "|||" & safeName & "|||" & safeValue & "|||" & (item 1 of elemPos as text) & "|||" & (item 2 of elemPos as text) & "|||" & (item 1 of elemSize as text) & "|||" & (item 2 of elemSize as text))
                            set collectedCount to collectedCount + 1
                            if collectedCount >= {_MAX_ELEMENTS} then exit repeat
                        end if
                    end if
                end if
            end try
        end repeat
    end try

    set AppleScript's text item delimiters to linefeed
    return outputLines as string
end tell
"""


_AX_SNAPSHOT_SCRIPT = _build_ax_snapshot_script()


def _build_ax_invoke_script(target_app: str | None = None) -> str:
    """The script of one element action: ``fill`` writes the value, anything else presses the element.

    Arguments: action, element index, text, and the role and name the snapshot reported for that element. Its answers
    are ``OK`` (delivered), ``STALE`` (the element at the index is not the one named: nothing was sent) and
    ``UNSUPPORTED`` (the element has no press action: nothing was sent); an error ends it with a number.
    """
    app_selector = _build_app_selector(target_app)
    return f"""
{_ESCAPE_HANDLERS}

{_ELEMENT_HANDLERS}

on run argv
    set actionName to item 1 of argv
    set elemIndex to item 2 of argv as integer
    set inputText to item 3 of argv
    set expectedRole to item 4 of argv
    set expectedName to item 5 of argv

    tell application "System Events"
        {app_selector}
        try
            if value of attribute "AXMinimized" of window 1 of targetApp is true then
                set value of attribute "AXMinimized" of window 1 of targetApp to false
                delay 0.05
            end if
        end try
        set uiElements to entire contents of window 1 of targetApp
        set elem to item elemIndex of uiElements
        -- The index counted a fresh list, so it names the element the snapshot saw only if that element still stands
        -- there. Nothing is sent to anything else, and an element that cannot be read is not that one.
        try
            set elemFieldList to my elementFields(elem, role of elem)
        on error
            return "STALE"
        end try
        if not my isSameElement(elemFieldList, expectedRole, expectedName) then return "STALE"
        if actionName is "fill" then
            set value of elem to inputText
            return "OK"
        end if
        -- `perform` ignores an action the element does not have and reports success, so the list decides.
        set canPress to true
        try
            set canPress to "AXPress" is in (name of actions of elem)
        end try
        if not canPress then return "UNSUPPORTED"
        perform action "AXPress" of elem
        return "OK"
    end tell
end run
"""


_AX_INVOKE_SCRIPT = _build_ax_invoke_script()

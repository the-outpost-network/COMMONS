"""English UI strings."""

APP_NAME = "Commons"
SIGN_IN_WITH_MATRIX = "Sign in with your chat account"
SIGN_IN_ACCOUNT = "The account you use in the Element app (Matrix)."
SIGN_IN_NO_ACCOUNT = "No account yet? Ask an admin for an invite link."
SIGNED_IN_AS = "Signed in as"
# One-time links and codes: a Copy button next to them (app.js; without it, select the text).
COPY = "Copy"
COPIED = "Copied"
SETTINGS_TITLE = "Community settings"
# Settings tables on phones: the details of a row on one line, empty ones left out.
SETTINGS_ROW_CAPACITY = "capacity {n}"
SETTINGS_ROW_WARN = "warn below {n}"
SETTINGS_ROW_WORDS = "chat words: {words}"
SETTINGS_INTRO = "The rules and values Commons uses. Only admins can see and change them."

# --- The page shell (base.html) ------------------------------------------------
WORDMARK = "Commons"
NAV_BOARD = "Board"
NAV_SETTINGS = "Settings"
RESOURCES_TAB = "Resources"
MEMBERS_TAB = "Members"
ROLE_NAMES = {"admin": "Admin", "board": "Board member", "member": "Member", "visitor": "Visitor"}
ACCOUNT_LABEL = "Account: {name}, {role}"
FOOTER_LINE = (
    "{community} runs Commons on its own box. No cloud, no outside AI: the data stays here."
)
FOOTER_COMMUNITY = "This community"
FOOTER_NAV = "About Commons"
FOOTER_SOURCE = "Source code (AGPL)"
# Dates on web pages (app.base.textfmt.web_time): "Today 08:27", "Sat 14 Nov 08:27".
RELATIVE_DAYS = {-1: "Yesterday", 0: "Today", 1: "Tomorrow"}
LOG_OUT = "Log out"
LOG_OUT_EVERYWHERE = "Log out on all devices"
LOGGED_OUT_TITLE = "Logged out"
LOGGED_OUT = "You are logged out."
SIGN_IN_FAILED_TITLE = "Sign-in failed"
SIGN_IN_FAILED = "Sign-in did not work. Please try again."
SIGN_IN_EXPIRED = "The sign-in took too long or was started in another browser. Please try again."
SIGN_IN_CANCELLED = "Sign-in was cancelled."
NOT_A_MEMBER = "Your membership has been deactivated. Ask an admin if this is a mistake."
TOO_MANY_REQUESTS = "Too many attempts. Please wait a minute and try again."
NOT_SIGNED_IN = "Please sign in first."
FORBIDDEN = "You don't have permission to see this page."
CSRF_FAILED = "This page has expired. Please reload it and try again."
BAD_REQUEST = "This request could not be processed. Please reload the page and try again."
BACK = "Back to the start page"
NOT_FOUND = "There is nothing at this address. It may have been moved or removed."
# Headings of message pages (message.html), by HTTP status.
MESSAGE_TITLES = {
    400: "Something went wrong",
    401: "Please sign in",
    403: "No access",
    404: "Page not found",
    409: "That didn't work",
    410: "No longer valid",
    413: "Too much at once",
    429: "Too many attempts",
    502: "Sign-in failed",
}
MESSAGE_TITLE_OTHER = "Something went wrong"
CSRF_FAILED_TITLE = "This page has expired"
DISMISS = "Dismiss"

# --- Admin: members (app/base/admin.py) ------------------------------------------
ADMIN_MEMBERS_TITLE = "Members"
ADMIN_INVITES = "Invite someone"
ADMIN_INVITES_INTRO = (
    "Create an invite and send the link to the new person (in a chat or a message). "
    "With it they choose their own username and password, for the chat and for Commons. "
    "The link works once and for {hours} hours. Everyone starts as member; give extra "
    "roles in the list above once they have joined."
)
ADMIN_INVITE_NOTE = "Note for admins (optional, e.g. who it is for)"
ADMIN_INVITE_ROLE = "Role they get"
ADMIN_INVITE_UNTIL = "Role ends after (optional)"
ADMIN_INVITE_UNTIL_HINT = "For a visitor: the last day of their stay. Empty: the role doesn't end."
ADMIN_ROLE_UNTIL = "until {date}"
ADMIN_CREATE_INVITE = "Create invite"
ADMIN_NEW_INVITE = (
    "Invite created. Send this link now: it is shown only once. It expires {expires}."
)
ADMIN_INVITE_LINK = "Invite link"
ADMIN_NEW_INVITE_CODE = "Code (in case they sign up in the Element app instead):"
ADMIN_OPEN_INVITES = "Open invites"
ADMIN_COL_NOTE = "Note"
ADMIN_COL_CREATED = "Created by"
ADMIN_COL_EXPIRES = "Expires"
ADMIN_REVOKE_INVITE = "Withdraw"
ADMIN_NO_MAS = "Invites need the Matrix admin connection, which is not configured."
ADMIN_MAS_FAILED = "The chat server did not answer. Nothing was changed; try again."
ADMIN_COL_MEMBER = "Member"
ADMIN_COL_ROLES = "Roles"
ADMIN_COL_STATUS = "Status"
ADMIN_COL_ACTIONS = "Actions"
ADMIN_ACTIVE = "active"
ADMIN_DEACTIVATED = "deactivated"
ADMIN_GRANT = "Make {role}"
ADMIN_REVOKE = "Remove {role}"
ADMIN_ROLE_ACTIONS = "Roles of {name}"
ADMIN_DEACTIVATE = "Deactivate account"
ADMIN_DEACTIVATE_HINT = (
    "Deactivating signs someone out and locks their chat account; Reactivate undoes it."
)
ADMIN_MEMBERS_NOTE = (
    "Every account on the chat server has a Commons account. Delete is for test accounts "
    "and mistakes."
)
ADMIN_REACTIVATE = "Reactivate"
ADMIN_DELETE = "Delete"
ADMIN_DELETE_TITLE = "Delete member"
ADMIN_DELETE_QUESTION = "Delete {user} for good?"
ADMIN_DELETE_EFFECTS = (
    "Their Commons membership, roles, sessions and sign-in history are removed.",
    "Their chat account is closed for good: they are signed out everywhere, leave all "
    "rooms, and their profile and messages are erased.",
    "The username can never be used again (Matrix does not reuse usernames).",
    "This can't be undone. To only block someone for now, use Deactivate instead.",
)
ADMIN_DELETE_CONFIRM = "Yes, delete for good"
ADMIN_DELETE_CANCEL = "Cancel"
ADMIN_DELETE_HAS_HISTORY = (
    "{user} can't be deleted because Commons has records of what they did "
    "(e.g. invites or roles they gave). Deactivate them instead; their history stays."
)
ADMIN_DELETE_SELF = "You can't delete yourself. Ask another admin."
ADMIN_DONE = {
    "deactivated": "{name} is deactivated: signed out, and their chat account is locked.",
    "deactivated_here": "{name} is deactivated and signed out of Commons.",
    "reactivated": "{name} is active again, and their chat account is unlocked.",
    "reactivated_here": "{name} is active again.",
    "deleted": "Member deleted.",
    "invite_revoked": "Invite withdrawn.",
    "updated": "Member updated.",
}
ADMIN_LAST_ADMIN = (
    "{user} is the last active person who can manage members. Make someone else admin "
    "first, so Commons always has someone who can."
)
ADMIN_MEMBER_ROLE_FIXED = "This is their only role. To end someone's access, deactivate them."
ADMIN_UNKNOWN_ROLE = "Unknown role."

# --- Admin: resource categories (app/resources/admin_resources.py) -------------------
RESOURCES_TITLE = "Resources"
RESOURCES_NEW_TITLE = "Add resource"
RESOURCES_EDIT_TITLE = "Edit resource"
RESOURCES_DELETE_TITLE = "Delete resource"
RESOURCES_INTRO = (
    "What the community keeps track of. Members log readings, use and refills for "
    "these in the chat; the level is worked out from those entries."
)
RESOURCES_NOTE = (
    "Resources with entries can't be deleted, so their history stays readable: "
    "archive them instead. Archived resources disappear from the chat and the board."
)
RESOURCES_DONE = {
    "created": "Resource added.",
    "updated": "Resource saved.",
    "archived": "Resource archived. Its history stays.",
    "restored": "Resource restored.",
    "deleted": "Resource deleted.",
}
RESOURCES_NOT_A_NUMBER = "Enter a number, or leave it empty."
RESOURCES_WHOLE_DAYS = "Enter whole days."
# The Kind column in the settings table (the values stay "stock" and "flow").
RESOURCES_KIND_LABELS = {"stock": "Level", "flow": "Use only"}
RESOURCES_KIND_HELP = {
    "stock": "Level: read now and then and topped up (a tank, the woodshed)",
    "flow": "Use only: only what is used and refilled, no level readings (gas bottles)",
}
RESOURCES_FIELDS = {
    "name": ("Name", "As members see it, e.g. Water tank"),
    "slug": ("Short name", "One word, e.g. water; chat and the history use it. Fixed later."),
    "unit": ("Unit", "e.g. l, m³, baskets, %"),
    "kind": ("Kind", ""),
    "shortage_threshold": ("Warn below", "Optional. The community gets an alert below this level."),
    "capacity": ("Capacity", "Optional. A full tank or woodshed, for the level bar."),
    "forecast_horizon_days": ("Forecast days", "How far ahead the forecast looks (1 to 365)."),
    "aliases": ("Chat words", "Other words members use, comma separated, e.g. wood, logs"),
}
# --- Admin: usage history (app/resources/history.py) ------------------------------
HISTORY_TITLE = "{name}: history"
HISTORY_LINK = "History"
HISTORY_INTRO = (
    "Every entry in the chosen period, what it counts for today, and the corrections "
    "next to it. Only admins see this page; members see the current level in the chat."
)
HISTORY_BAD_DATE = "Pick a valid '{what}' date."
HISTORY_FROM_AFTER_TO = "The 'from' date is after the 'to' date."
HISTORY_TOO_LONG = "Pick at most {n} days."
HISTORY_CHART_LEVEL = "Level at the end of each {unit_of_time}"
HISTORY_CHART_USE = "Used per {unit_of_time}"
HISTORY_EMPTY = "Nothing logged in this period."
HISTORY_STATUS = {
    "counted": "counts",
    "corrected": "corrected",
    "undone": "undone",
    "correction": "correction",
}
HISTORY_TYPES = {"reading": "Reading", "use": "Used", "add": "Added", "correction": "Correction"}
HISTORY_CSV_NOTE = "The CSV holds the same rows, with member names: keep it within the admins."
RESOURCES_DELETE_QUESTION = "Delete {name} for good?"
RESOURCES_DELETE_EFFECTS = (
    "It disappears from the settings, the chat and the board.",
    "Only possible while nobody has logged anything for it.",
    "To keep it out of sight but keep its history, archive it instead.",
)

# --- Calendar (app/calendar/calendar_page.py) ----------------------------------------
CAL_NAV = "Calendar"
CAL_TITLE = "Calendar"
CAL_INTRO = (
    "What happens when, and who has which vehicle or tool. Everyone sees every event and rental."
)
CAL_RENT = "Rent something"
CAL_MONTH = "Month"
CAL_WEEK = "Week"
CAL_TODAY = "Today"
CAL_PREV = "Earlier"
CAL_NEXT = "Later"
CAL_ALL = "Everything"
CAL_TYPES = {"space": "Spaces", "vehicle": "Vehicles", "tool": "Tools"}
CAL_WEEKDAYS = ("Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun")
CAL_MORE = "+{n} more"
CAL_NOTHING = "Nothing planned."
CAL_NOTHING_RENTED = "Nothing rented."
CAL_MONTH_EMPTY = "Nothing is rented in {month}."
CAL_FILTER = "Show"
CAL_VIEW = "View"
CAL_EARLIER_EMPTY = "Nothing on the earlier days of this week."
CAL_SUBMIT = "Rent it"
CAL_NOW = "Out right now"
CAL_WITH_UNTIL = "{name} is with {who} until {until}"
CAL_YOU = "you"  # your own rental, in place of the renter's name
CAL_LAST_WITH = "{who} had {name} last, until {until}."
# The time on a rental in the grids, other than a start and end on the same day.
CAL_FROM = "from {time}"
CAL_UNTIL = "until {time}"
CAL_ALL_DAY = "all day"
CAL_PHONE_LINK = "Phone calendar"
CAL_NEW_TITLE = "Rent something"
CAL_PICK_THING = "Pick what you want to rent."
CAL_CONFLICT = "{name} is already rented then, by {who}: {when}."
CAL_CONFLICT_SEE = "See {day} in the calendar"
CAL_NOTHING_TO_RENT = "Nothing can be rented yet."
CAL_NOTHING_TO_RENT_ADMIN = "Add the vehicles and tools members rent, e.g. the car or the saw."
CAL_ADD_THING = "Add a thing to rent"
CAL_BAD_TIME = "The {what} isn't a valid time."
CAL_FIELDS = {
    "thing": ("What", ""),
    "start": ("Start", "Leave empty to start now."),
    "end": (
        "Until",
        "Optional. Without an end, the rental lasts {hours} hours from the start. "
        "It ends then by itself; you get a message.",
    ),
    "note": ("Note", "Optional, e.g. cutting firewood. Everyone sees it."),
    "destination": (
        "Where to",
        "Vehicles only, e.g. to town for shopping, so others can ask for an errand or come along.",
    ),
    "reason": ("Reason", "Told to the member and written to the decision log."),
}
CAL_RENTAL_TITLE = "Rental: {name}"
CAL_RENTED_BY = "Rented by"
CAL_WHEN = "When"
CAL_STATUS_RETURNED = "Given back early, {when}."
CAL_STATUS_ENDED = "Ended {when}."
CAL_STATUS_CANCELLED = "Cancelled {when}."
CAL_STATUS_CANCELLED_REASON = "Cancelled {when} by an admin: {reason}"
CAL_CHANGE = "Change"
CAL_CHANGE_ADMIN = "Change (as admin, written to the decision log)"
CAL_SAVE = "Save"
CAL_RETURN = "Give it back"
CAL_CANCEL = "Cancel rental"
CAL_ADMIN_CANCEL = "Cancel as admin"
CAL_START_FIXED = "It has started, so the start stays."
CAL_BACK = "Back to the calendar"
CAL_DONE = {
    "rented": "Rented. It's in the Commons room too.",
    "changed": "Saved.",
    "returned": "Given back. Thanks!",
    "cancelled": "Cancelled.",
}

# --- Phone calendar (app/calendar/phone_calendar.py) ---------------------------------
PHONE_TITLE = "Phone calendar"
PHONE_INTRO = (
    "Your dates in your phone's calendar. Subscribe to your link once; "
    "whatever is new or changed shows up there by itself, usually within an hour."
)
PHONE_ONLY_MINE = (
    "It shows only what is yours: your rentals and stays, and the events you are invited to."
)
PHONE_NETWORK = (
    "It works while your phone is at the Outpost or connected to its VPN, like the rest of Commons."
)
PHONE_HOW = (
    (
        "iPhone and iPad",
        "Settings → Apps → Calendar → Calendar Accounts → Add Account → Other → "
        "Add Subscribed Calendar, then paste the link.",
    ),
    ("Mac", "Calendar → File → New Calendar Subscription, then paste the link."),
    (
        "Android",
        "Install the free app ICSx⁵ and add the link there; your dates then appear "
        "in your normal calendar.",
    ),
    (
        "Google Calendar",
        "Doesn't work: Google fetches calendars from the internet, and Commons isn't "
        "reachable from there.",
    ),
)
PHONE_NONE = "You have no link yet."
PHONE_MAKE = "Make my link"
PHONE_REMAKE = "Make a new link"
PHONE_REMAKE_HINT = "Your current link then stops working."
PHONE_ACTIVE = "Your current link was made {when}."
PHONE_SHOWN_ONCE = "Copy it now: Commons shows it only once. Treat it like a password."
PHONE_REVOKE = "Stop my link"
PHONE_REVOKE_HINT = "Lost your phone? Stop the link and make a new one."
PHONE_DONE = {
    "created": "Your new link is ready.",
    "revoked": "Your link no longer works.",
}
ICS_CALENDAR_NAME = "Commons: my calendar"
ICS_GOING_TO = " → {destination}"
ICS_RENTED_IN = "Rented in Commons."

# --- Admin: rentable things (app/rentals/admin_rentable.py) ----------------------------
RENTABLE_TITLE = "Things to rent"
RENTABLE_NEW_TITLE = "Add a thing"
RENTABLE_EDIT_TITLE = "Edit thing"
RENTABLE_DELETE_TITLE = "Delete thing"
RENTABLE_BACK = "Back to things to rent"
RENTABLE_INTRO = (
    "Vehicles and tools members rent. Rentals of a vehicle can say where "
    "the member is going, so others can ask for an errand or come along."
)
RENTABLE_NOTE = (
    "Things with rentals can't be deleted, so the calendar's history stays "
    "readable: archive them instead. Archived things can't be rented."
)
RENTABLE_EMPTY = "Nothing to rent yet. Add the first thing."
RENTABLE_DONE = {
    "created": "Thing added.",
    "updated": "Thing saved.",
    "archived": "Thing archived. Its rentals stay.",
    "restored": "Thing restored.",
    "deleted": "Thing deleted.",
}
RENTABLE_TYPES = {"space": "Space", "vehicle": "Vehicle", "tool": "Tool"}
RENTABLE_TYPE_HELP = {
    "vehicle": "Vehicle: rentals can say where to, e.g. the car",
    "tool": "Tool: something to borrow, e.g. the saw",
}
RENTABLE_FIELDS = {
    "name": ("Name", "As members see it, e.g. Car"),
    "type": ("Type", ""),
    "location": ("Where it is", "Optional, e.g. the barn"),
    "description": ("Description", "Optional. What to know before renting it."),
}
RENTABLE_DELETE_QUESTION = "Delete {name} for good?"
RENTABLE_DELETE_EFFECTS = (
    "It disappears from the settings, the chat and the calendar.",
    "Only possible while nobody has rented it.",
    "To keep it out of sight but keep its rentals, archive it instead.",
)

# --- Settings: places to sleep (app/bookings/admin_places.py) ---------------------------
PLACES_TITLE = "Places to sleep"
PLACES_BACK = "Back to places to sleep"
PLACES_SPACES = "Spaces"
PLACES_INTRO = (
    "Where people can sleep: the beds in a room, and how many tents and vans fit on a "
    "meadow or field. A tent takes camping spots; a van takes one parking spot."
)
PLACES_SPACE = "Space"
PLACES_BEDS = "Beds"
PLACES_SPOTS = "Room for tents and vans"
PLACES_SPOTS_LINE = "{camping} camping spots, {parking} parking spots"
PLACES_BED_LINE = "{name}, sleeps {people}"
PLACES_NO_SPOTS = "None"
PLACES_NO_BEDS = "No beds."
PLACES_ADD_BED = "Add a bed"
PLACES_NO_SPACES = "No spaces yet. Add the rooms with beds and the meadows for tents and vans."
PLACES_NEW_SPACE = "Add a space"
PLACES_EDIT_SPACE = "Edit {name}"
PLACES_NEW_BED = "Add a bed to {space}"
PLACES_EDIT_BED = "Edit {name} in {space}"
PLACES_TENTS = "Our tents"
PLACES_TENTS_INTRO = "Tents that belong to the community, for anyone to sleep in."
PLACES_TENT = "Tent"
PLACES_SLEEPS = "Sleeps"
PLACES_TAKES = "Camping spots it takes"
PLACES_TENT_LINE = "sleeps {people}, takes {spots} camping spots"
PLACES_NO_TENTS = "No tents of the community's yet."
PLACES_NEW_TENT = "Add a tent"
PLACES_EDIT_TENT = "Edit {name}"
PLACES_NOTE = (
    "Archived places aren't offered any more. Once someone has slept in one, it can only "
    "be archived, so the history stays readable."
)
PLACES_FIELDS = {
    "name": ("Name", "As people know it, e.g. School, Lower meadow, Bunk 1, Bell tent."),
    "description": ("Description", "Optional. What to know before sleeping there."),
    "camping_spots": ("Camping spots", "How many small tents fit. 0 if none."),
    "parking_spots": ("Parking spots", "How many vans can stand here overnight. 0 if none."),
    "capacity": ("Sleeps", "How many people, e.g. 2 for a double bed."),
    "spots_needed": ("Camping spots it takes", "1 for a small tent, more for a big one."),
}
PLACES_DONE = {
    "space_added": "Space added.",
    "space_changed": "Space saved.",
    "bed_added": "Bed added.",
    "bed_changed": "Bed saved.",
    "tent_added": "Tent added.",
    "tent_changed": "Tent saved.",
    "archived": "Archived.",
    "restored": "Restored.",
    "deleted": "Deleted.",
    "bookings_saved": "Booking settings saved.",
}
PLACES_SPACE_NAME_TAKEN = "There is already a space called {name}"
PLACES_BED_NAME_TAKEN = "{space} already has a bed called {name}"
PLACES_TENT_NAME_TAKEN = "There is already a tent called {name}"
PLACES_SPACE_ARCHIVED = "{name} is archived: restore it first"
PLACES_HAS_HISTORY = "Someone has slept in {name}: archive it instead"
PLACES_DELETE_TITLE = "Delete a place"
PLACES_DELETE_QUESTION = "Delete {name} for good?"
PLACES_DELETE_EFFECTS = (
    "It disappears from the settings and isn't offered any more.",
    "Only possible while nobody has slept in it.",
    "To keep it out of sight but keep its history, archive it instead.",
)
PLACES_ARCHIVE_TITLE = "Archive {name}?"
PLACES_ARCHIVE_UPCOMING = (
    "These bookings still use it. They stay as they are; change or cancel them if needed."
)
PLACES_ARCHIVE_BOOKING = "{who}: {first} to {leaving}, {people} people"
PLACES_ARCHIVE_YES = "Archive anyway"
PLACES_ARCHIVE_NAMES_REMOVED = "Someone"
PLACES_BOOKINGS = "Bookings"
PLACES_BOOKINGS_SETTINGS_BAD = "Use a whole number of days, at least 30."
PLACES_BOOKINGS_SETTINGS = {
    "needs_confirmation": (
        "Bookings need a confirmation",
        "The board or an admin confirms each stay. Until then it is a request and its "
        "place is held. Without this, a booking counts at once.",
    ),
    "names_kept_days": (
        "Keep names for (days)",
        "After the day of leaving, who stayed, notes and reasons are removed after this "
        "many days. The days and the number of people stay, for the forecast.",
    ),
}

# --- Checklists for arriving and leaving (app/bookings/checklists.py) ----------------
CHECKLISTS_TITLE = "Checklists"
CHECKLISTS_INTRO = (
    "What someone should do when they arrive and before they leave. Members see the "
    "points that apply to their stay on their bookings page and in chat, and can tick "
    "them off; nobody else sees what they ticked."
)
CHECKLIST_NAMES = {"arriving": "When you arrive", "leaving": "Before you leave"}
CHECKLIST_NEW = "Add a point"
CHECKLIST_NONE = "No points yet."
CHECKLIST_TEXT = "What to do"
CHECKLIST_TEXT_HINT = "In plain words, as you would tell a guest."
CHECKLIST_WHICH = "Checklist"
CHECKLIST_ONLY = "For whom"
CHECKLIST_ONLY_EVERYONE = "Everyone"
CHECKLIST_ONLY_LAST = "Only the last person who leaves"
CHECKLIST_ONLY_SPACE = "Only who slept in or on {space}"
CHECKLIST_ONLY_KIND = {
    "bed": "Only who slept in a bed",
    "our_tent": "Only who slept in one of our tents",
    "own_tent": "Only who slept in their own tent",
    "own_van": "Only who slept in their own van",
}
CHECKLIST_ONLY_LAST_HINT = (
    "Commons counts someone as the last when nobody else is booked after them. People "
    "can be here without a booking, so it says so."
)
CHECKLIST_BAD_ONLY = "choose who this point is for from the list"
CHECKLIST_EDIT_TITLE = "Change a point"
CHECKLIST_NEW_TITLE = "A new point"
CHECKLIST_UP = "Up"
CHECKLIST_DOWN = "Down"
CHECKLIST_DELETE_ASK = "Delete this point? What members ticked of it goes too."
CHECKLIST_DONE = {
    "added": "Point added.",
    "changed": "Point saved.",
    "moved": "Moved.",
    "deleted": "Deleted.",
}
# The bookings page and the chat.
CHECKLIST_TICK = "Done"
CHECKLIST_UNTICK = "Not done"
CHECKLIST_LAST_NOTE = "For the last person who leaves: you said nobody else is here."
CHECKLIST_WHO_STAYS = "Nobody else is booked after you. Is anyone else still on the property?"
CHECKLIST_WHO_STAYS_HINT = (
    "People can be here without a booking. If nobody is, a few more points are yours."
)
CHECKLIST_SOMEONE_STAYS_BUTTON = "Someone is still here"
CHECKLIST_I_AM_LAST_BUTTON = "I'm the last"
CHECKLIST_SOMEONE_STAYS_SAID = (
    "You said someone else is still here, so the points for the last person aren't yours."
)
CHECKLIST_CHANGE_ANSWER = "Change the answer"
CHECKLIST_HEAD = {
    "arriving": "The checklist for arriving:",
    "leaving": "The checklist for leaving:",
}
CHECKLIST_LINE = "{number}. {text}"
CHECKLIST_LINE_DONE = "{number}. {text} (ticked off)"
CHECKLIST_LAST_SAID = "   (For the last person who leaves; they said nobody else is here.)"
CHECKLIST_ASK_WHO_STAYS = (
    "Nobody else is booked after this stay, but people can be here without a booking. "
    "Ask whether anyone else is still on the property: if nobody is, the points for the "
    "last person who leaves are theirs too (who_stays)."
)
CHECKLIST_SOMEONE_STAYS = (
    "They said someone else is still here, so the points for the last person who leaves "
    "are not theirs."
)
CHECKLIST_WHO_STAYS_SAID = {
    True: "Written down: someone else is still on the property.",
    False: "Written down: nobody else is on the property.",
}
CHECKLIST_EMPTY = {
    "arriving": "The community has written no checklist for arriving.",
    "leaving": "The community has written no checklist for leaving.",
}
CHECKLIST_NO_SUCH_POINT = "There is no point {number} on that checklist."
CHECKLIST_TICKED = "Ticked off: {points}."
CHECKLIST_UNTICKED = "No longer ticked off: {points}."

# --- Tasks (app/tasks/tasks.py) ----------------------------------------------------
TASK_NEEDS_TITLE = "A task needs a few words that say what to do."
TASK_BAD_SIZE = "Choose the size from the list: under an hour, half a day, or a day or more."
TASK_DEACTIVATED = "Your membership is deactivated, so you can't do this."
TASK_NOT_CREATOR = "You may not create tasks. Ask someone from the board."
TASK_NOT_TAKER = "You may not take tasks. Ask someone from the board."
TASK_NOT_ASSIGNER = (
    "Only the board and admins give a task to someone else. You can take it yourself."
)
TASK_NOT_YOURS_TO_CHANGE = (
    "You can change or cancel only a task you created, while nobody else has it. "
    "Ask someone from the board."
)
TASK_NOT_YOURS = "This task isn't yours. Ask whoever has it, or someone from the board."
TASK_NOBODY_HAS_IT = "Nobody has this task, so there is nothing to hand back."
TASK_TAKEN = "{who} has this task already."
TASK_SOMEONE = "Someone"
TASK_MEMBER_DEACTIVATED = "This membership is deactivated; choose someone else."
TASK_CANCELLED = "This task was cancelled."
TASK_ALREADY_DONE = "This task is done already."
TASK_NOT_DONE = "This task isn't done, so there is nothing to undo."
TASK_ONLY_WHO_MARKED_IT = "Only the person who marked it done can undo that."
TASK_REOPEN_SAME_DAY = (
    '"Done" can be undone only on the day it was marked. Create a new task instead.'
)
TASK_BAD_DAY = "Write the day as a date, e.g. 2027-01-15."
TASK_BAD_RESOURCE = "Choose the resource from the list."
TASK_FROM_COMMONS = "COMMONS, from the forecast"
# What COMMONS tells people about tasks (app/tasks/messages.py): facts for its agent.
TASK_MESSAGE_DESCRIPTION = " More about it: {text}"
TASK_YOURS_FACTS = "{by} gave them a task: {task}.{more}"
TASK_NOW_OPEN = "Nobody has it now; it is open for anyone to take."
TASK_NOW_WITH = "{who} has it now."
TASK_HAD_IT = ", which {who} had"
TASK_HANDED_BACK_FACTS = "{by} handed back the task {task}{had}. {now}"
TASK_FINISHED_FACTS = "{by} marked the task {task} as done. {creator} created it."
TASK_CHANGED_FACTS = (
    "{by} changed a task they have. Before, it was: {before}. Now it is: {task}.{more}"
)
TASK_CANCELLED_FACTS = "{by} cancelled the task {task}. Nobody needs to do it any more."
TASK_TAKEN_AWAY_FACTS = "{by} took the task {task} from them; it isn't theirs any more. {now}"
TASK_REOPENED_FACTS = "{by} marked the task {task} as not done after all. They still have it."
TASK_DUE_TOMORROW_FACTS = (
    "A task they have is due tomorrow and isn't marked done: {task}. {by} gave or created it.{more}"
)
TASK_OVERDUE_FACTS = (
    "A task they have was due yesterday and isn't marked done: {task}. {by} gave or created it. "
    "Only whoever created it, or the board, can move its due date."
)
TASK_OVERDUE_TO_GIVER_FACTS = (
    "A task they gave or created was due two days ago and isn't marked done: {task}. {who} "
    "has it. COMMONS reminded {who} yesterday and won't again."
)
FEED_TASK_OPEN = (
    "A new task nobody has yet: {task}.{more} {who} created it. Anyone can take it on the "
    "Tasks page or by telling COMMONS in their private chat."
)
FEED_TASK_DONE = "{who} finished the task {task}."
# The Tasks page (/tasks).
TASKS_NAV = "Tasks"
TASKS_TITLE = "Tasks"
TASKS_NEW = "New task"
TASKS_MINE = "Your tasks"
TASKS_MINE_NONE = "You have no tasks. Take an open one below, or create one."
TASKS_OTHERS = "Open tasks"
TASKS_OTHERS_NONE = "Nothing is open right now."
TASKS_DONE_LATELY = "Done lately"
TASKS_DONE_NONE = "Nothing was done in the last two weeks."
TASKS_TAKE = "I'll do it"
TASKS_DONE = "Done"
TASKS_BROUGHT = "Brought ({unit})"
TASKS_BROUGHT_HINT = "Empty if it brought nothing"
TASK_BAD_AMOUNT = "Write what was brought as a number, e.g. 3 or 2.5."
TASK_ENTRY = "Logged with it: {entry}"
TASK_FOLLOWS_VOTE = "Follows from the vote \u201c{question}\u201d"
TASK_VOTE_UNDECIDED = "A task can only follow from a vote that ended with a winning answer."
TASKS_FROM_VOTE = "Tasks that follow"
TASKS_FROM_VOTE_NONE = "No tasks yet."
TASKS_ADD_FOR_VOTE = "Add a task"
TASK_CHAT_FOLLOWS_VOTE = "following vote #{id} \u201c{question}\u201d"
TASK_CHAT_FROM_VOTE = "It follows from vote #{id} \u201c{question}\u201d."
TASKS_DUE = "due {day:%a %-d %b}"
TASKS_OVERDUE = "overdue"
TASKS_NOBODY = "nobody yet"
TASKS_HAS_IT = "{who} has it"
TASKS_DID_IT = "done by {who}, {day:%a %-d %b}"
TASKS_CANCELLED = "cancelled"
TASK_SIZES = {"hour": "under an hour", "half_day": "half a day", "day_or_more": "a day or more"}
TASK_FIELD_TITLE = "What to do"
TASK_FIELD_TITLE_HINT = 'A few words, e.g. "Collect firewood".'
TASK_FIELD_DESCRIPTION = "More about it"
TASK_FIELD_DUE = "Done by"
TASK_FIELD_SIZE = "How long it takes"
TASK_FIELD_RESOURCE = "Resource"
TASK_FIELD_PERSON = "Who does it"
TASK_FIELD_NONE = "—"
TASK_FIELD_OPTIONAL = "Optional."
TASK_CREATE = "Create the task"
TASK_SAVE = "Save"
TASK_BACK = "All tasks"
TASK_CREATED_BY = "Created by {who}"
TASK_HAND_BACK = "Hand it back"
TASK_CANCEL = "Cancel the task"
TASK_REOPEN = "Not done after all"
TASK_CHANGE_TITLE = "Change the task"
TASKS_BOARD_TITLE = "Tasks"
TASKS_BOARD_OPEN = "{n} open"
TASKS_BOARD_NONE = "Nothing to do right now."
TASKS_BOARD_NEXT = "Next due:"
TASKS_BOARD_ALL = "All tasks"
# Tasks in the private chat (app/tasks/chat.py): facts for the model.
TASK_CHAT_YOURS = "Tasks the member has: {tasks}."
TASK_CHAT_YOURS_NONE = "The member has no tasks."
TASK_CHAT_OPEN = "Open tasks nobody has yet, due first: {tasks}."
TASK_CHAT_OPEN_NONE = "There are no open tasks nobody has."
TASK_CHAT_DUE = "due {day}"
TASK_CHAT_FOR = "for {who}"
TASK_CHAT_AND_MORE = "and {n} more on the Tasks page"
TASK_CHAT_NONE_TO_PICK = "There is no such task to choose from. Nothing was changed."
TASK_CHAT_NO_SUCH = "No task fits those words. Nothing was changed. The tasks are: {tasks}."
TASK_CHAT_WHICH = "More than one task could be meant: {tasks}. Nothing was changed. Ask which."
TASK_CHAT_NO_PERSON = "No member is called {name}. Nothing was changed."
TASK_CHAT_WHICH_PERSON = (
    "More than one member could be meant: {names}. Nothing was changed. Ask which."
)
TASK_CHAT_PAST_DAY = "That day has passed. Nothing was changed."
TASK_CHAT_DRAFT = (
    "Not created yet. The task as written down: {what}. Tell the member and ask if it is right."
)
TASK_CHAT_ASSIGN_DRAFT = (
    "Not assigned yet: {task} would go to {who}. Ask the member if that is right."
)
TASK_CHAT_ALREADY_WAITING = (
    "Not created: {what} is already written down and waits for the member's yes. "
    "If they said yes, confirm_task creates it."
)
TASK_CHAT_NO_DRAFT = "There is no task waiting for a yes. Nothing was changed."
TASK_CHAT_NOT_SEEN = "The member hasn't seen the task yet. Tell them what it is and ask first."
TASK_CHAT_MEANT = (
    "Nothing was created or assigned. You wrote to the member about something else after "
    "this task, so their yes may be to that. Ask them if they mean the task: {what}."
)
TASK_CHAT_GONE = "That task or member is no longer there. Nothing was changed."
TASK_CHAT_CREATED = "Created: {task}."
TASK_CHAT_ASSIGNED = "Assigned: {task} is now {who}'s."
TASK_CHAT_TAKEN = "Done: the member has {task} now."
TASK_CHAT_FINISHED = "Marked as done: {task}."
TASK_CHAT_FINISHED_WITH = "Marked as done: {task}. Logged with it: {entry}."
TASK_CHAT_NEEDS_BROUGHT = (
    "Not done yet: {task} is for {resource}, so finishing it logs how much was brought,"
    " in {unit}. Nothing was changed. Ask, then finish it with that amount, or 0 if it"
    " brought nothing."
)
TASK_CHAT_BROUGHT = "Logged with it: {entry}."
TASK_CHAT_FOR_THIS_RESOURCE = (
    "The member has {task}, which is for {resource}. If what they logged finished it,"
    " finishing the task without an amount links this entry to it."
)
TASK_CHAT_HAS_IT = "{task}: {who} has it."
TASK_CHAT_NOBODY_HAS_IT = "{task}: nobody has it yet."
TASK_CHAT_DONE_BY = "{task}: done by {who} on {day}."
TASK_CHAT_HANDED_BACK = "Handed back: {task} is open for others again."
TASK_CHAT_MOVED = "Moved: {task}."

# --- Events (app/events/) ------------------------------------------------------------
EVENT_NEEDS_TITLE = "An event needs a few words that say what it is."
EVENT_NEEDS_START = "Say when it starts."
EVENT_NEEDS_PLACE = "Say where it is: choose a space, or add the link to a call."
EVENT_BAD_TIME = "Write the day and time, e.g. 2027-01-15 20:00."
EVENT_START_PAST = "That time has passed. Choose a later start."
EVENT_END_BEFORE_START = "It has to end after it starts."
EVENT_BAD_LINK = "Paste the whole link to the call, starting with https://."
EVENT_BAD_SPACE = "Choose the space from the list."
EVENT_SPACE_TAKEN = "{space} is taken then: {events}. Choose another time or another place."
EVENT_SPACE_TAKEN_BY = "\u201c{title}\u201d, {when}, hosted by {host}"
EVENT_SPACE_TAKEN_MORE = "and {n} more"
EVENT_SPACE_UNTIL = "{space} is reserved until {until}."
EVENT_BAD_PLACES = "Write how many people can come as a whole number from 1 to {most}."
EVENT_BAD_INVITE = "Choose who is invited from the list."
EVENT_BAD_ANSWER = "Answer with Yes, Maybe or No."
EVENT_BAD_GUESTS = "Write how many people you bring as a whole number, e.g. 2."
EVENT_NO_GUESTS = "This event is without guests from outside."
EVENT_DEACTIVATED = "Your membership is deactivated, so you can't do this."
EVENT_NOT_CREATOR = "You may not create events. Ask someone from the board."
EVENT_NOT_YOURS = "Only the host, the board and admins can change or cancel this event."
EVENT_NOT_INVITED = "This event is for other people, so you can't answer it."
EVENT_IS_CANCELLED = "This event was cancelled."
EVENT_IS_OVER = "This event is over."
EVENT_HAS_STARTED = "This event has started, so answers can't change any more."
EVENT_NEEDS_REASON = "Say in a few words why it is cancelled. Whoever wanted to come reads it."
EVENT_PLACES_TAKEN = "{n} people are coming already, so there can't be fewer places."
EVENT_FULL = "This event is full."
EVENT_ONE_LEFT = "There is only one place left."
EVENT_FEW_LEFT = "There are only {n} places left."
EVENT_SOMEONE = "Someone"
EVENT_CALL = "a call"
EVENT_CALL_AT = "a call at {link}"

EVENT_CHANGED_FACTS = "{by} changed the event \u201c{title}\u201d."
EVENT_CHANGED_TITLE = "It was called \u201c{old}\u201d and is now called \u201c{new}\u201d."
EVENT_CHANGED_WHEN = "It was {old} and is now {new}."
EVENT_SAME_WHEN = "The time is the same: {when}."
EVENT_CHANGED_WHERE = "The place was {old} and is now {new}."
EVENT_SAME_WHERE = "The place is the same: {where}."
EVENT_YOUR_ANSWER = (
    "Their answer is still {answer}. If the change matters to them, they can answer again, "
    "here or on the Events page, until it starts."
)
EVENT_CANCELLED_FACTS = (
    "{by} cancelled the event \u201c{title}\u201d ({when}). It won't happen. The reason: {reason}"
)

EVENT_NEW_FACTS = "{who} is hosting a new event: \u201c{title}\u201d, {when}, {where}."
EVENT_INVITED_HOW = (
    "They are invited. Ask if they are coming. They can tap \u2705 for yes, \U0001f914 for maybe "
    "or \u274c for no under this message, or tell you in their own words."
)
EVENT_INVITED_HOW_GUESTS = EVENT_INVITED_HOW + " They can bring guests from outside."
EVENT_ASKED_AGAIN_FACTS = (
    "They were invited to \u201c{title}\u201d, {when}, {where}, and haven't answered yet. {who} "
    "is the host. This is the only time you ask again."
)
EVENT_SOON_FACTS = (
    "A reminder: \u201c{title}\u201d, {when}, {where}, starts before long. {who} is the host."
)
EVENT_SOON_YES = "They said yes{guests}. If they can't come after all, they can tell you here."
EVENT_SOON_MAYBE = (
    "They said maybe. Ask if they are coming. They can tap \u2705 for yes, \U0001f914 for maybe "
    "or \u274c for no under this message, or tell you in their own words."
)
EVENT_SOON_HOST = "They are the host. People coming, with the host and all guests: {n}."
EVENT_DROPPED_OUT = (
    "{who} had said yes to \u201c{title}\u201d ({when}), which they host, and now can't come. "
    "People coming now, with the host and all guests: {n}."
)
EVENT_DROPPED_OUT_MAYBE = (
    "{who} had said maybe to \u201c{title}\u201d ({when}), which they host, and now won't come. "
    "People coming now, with the host and all guests: {n}."
)
EVENT_DROPPED_OUT_GUESTS = "The guests they wanted to bring aren't coming either: {n}."
EVENT_ROOM_HOW = (
    "All members are invited, and each gets an invitation in their private chat with you. "
    "They can answer there, or on the Events page."
)
EVENT_TAPPED = (
    "Your answer to \u201c{title}\u201d is {answer}{guests}. You can change it until it starts."
)
EVENT_TAPPED_GUESTS = "If you bring guests, tell me how many."

# Events in the chat (app/events/chat.py): facts for the model.
EVENT_CHAT_LINE = "#{id} \u201c{title}\u201d, {when}, {where}"
EVENT_CHAT_DRAFT_LINE = "\u201c{title}\u201d, {when}, {where}"
EVENT_CHAT_NO_END = "No end was given, so {space} will be reserved until {until}"
EVENT_CHAT_ONE_GUEST = ", with 1 guest"
EVENT_CHAT_GUESTS = ", with {n} guests"
EVENT_CHAT_COMING = "Coming ({n} with all guests): {who}."
EVENT_CHAT_NOBODY_YET = "nobody yet"
EVENT_CHAT_SAID = {"maybe": "Maybe: {who}.", "no": "Not coming: {who}."}
EVENT_CHAT_PLACES = "Places for at most {n} people."
EVENT_CHAT_AGENDA = "What happens there: {text}"
EVENT_CHAT_THEIR_ANSWER = "The member's answer: {answer}{guests}."
EVENT_CHAT_NOT_ANSWERED = "The member is invited and hasn't answered yet."
EVENT_CHAT_NOT_INVITED = "It is for other people: the member isn't invited."
EVENT_CHAT_AND_MORE = "And {n} more on the Events page."
EVENT_CHAT_NONE_TO_PICK = "No event is coming up that could be answered. Nothing was changed."
EVENT_CHAT_NO_SUCH = "No event fits those words. Nothing was changed. Coming up: {events}."
EVENT_CHAT_WHICH = "More than one event could be meant: {events}. Nothing was changed. Ask which."
EVENT_CHAT_NEEDS_TIME = "Nothing was written down: the member gave no time. Ask when it starts."
EVENT_CHAT_REFUSED = "Nothing was changed. {reason}"
EVENT_CHAT_ANSWERED = (
    "Saved. The member's answer to {event}: {answer}{guests}. People coming now, with all "
    "guests: {n}. They can change it until it starts."
)
EVENT_CHAT_HOST_SEES = " {host}, the host, can see it on the Events page."
EVENT_CHAT_HOST_TOLD = " It starts within a day, so {host}, the host, is told."
EVENT_CHAT_NOBODY = "No member or role is called {name}. Nothing was changed."
EVENT_CHAT_WHICH_PERSON = (
    "More than one member could be meant: {names}. Nothing was changed. Ask which."
)
EVENT_CHAT_DRAFT = (
    "Not created yet. The event as written down: {what}. Once it is created, everyone "
    "invited is told. Tell the member what it is and ask if it is right."
)
EVENT_CHAT_ALREADY_WAITING = (
    "Not created: {what} is already written down and waits for the member's yes. "
    "If they said yes, confirm_event creates it."
)
EVENT_CHAT_NO_DRAFT = "There is no event waiting for a yes. Nothing was changed."
EVENT_CHAT_NOT_SEEN = "The member hasn't seen the event yet. Tell them what it is and ask first."
EVENT_CHAT_MEANT = (
    "Nothing was created. You wrote to the member about something else after this event, "
    "so their yes may be to that. Ask them if they mean the event: {what}."
)
EVENT_CHAT_CREATED = (
    "Created: {event}. The member is the host and counted as coming. Everyone invited is told."
)

EVENTS_NAV = "Events"
EVENTS_TITLE = "Events"
EVENTS_NEW = "New event"
EVENTS_AHEAD = "Coming up"
EVENTS_AHEAD_NONE = "Nothing is planned yet."
EVENTS_PAST = "Past events"
EVENTS_PAST_NONE = "No events so far."
EVENTS_HOST = "Host: {who}"
EVENTS_ONE_COMING = "1 person coming"
EVENTS_N_COMING = "{n} people coming"
EVENTS_COMING_OF = "{n} of {places} places taken"
EVENTS_YOU_SAID = "you said {answer}"
EVENTS_YOU_BRING = "you bring {n}"
EVENTS_CANCELLED = "cancelled"
EVENTS_NONE_THAT_DAY = "No events."
EVENTS_BOARD_TITLE = "Next event"
EVENTS_BOARD_MORE = "{n} more coming up"
EVENT_ANSWERS = {"yes": "Yes", "maybe": "Maybe", "no": "No"}
# On the phone (app/events/dates.py).
ICS_EVENT_ANSWERED = "{answer}: {title}"
ICS_EVENT_OPEN = "Coming? {title}"
ICS_EVENT_CALL = "Call: {link}"
ICS_EVENT_ANSWER = "Answer in Commons"
ICS_EVENT_CHANGE = "Change your answer in Commons"
ICS_EVENT_SEE = "See it in Commons"
EVENT_ANSWER_LABEL = "Your answer to {title}"
EVENT_ARE_YOU_COMING = "Are you coming?"
EVENT_GUESTS = "Guests you bring"
EVENT_WHO = "Who is coming"
EVENT_WHO_WANTED = "Who had answered"
EVENT_SAID_YES = "Yes:"
EVENT_SAID_MAYBE = "Maybe:"
EVENT_SAID_NO = "No:"
EVENT_PLUS = " +{n}"
EVENT_NOBODY_ANSWERED = "Nobody has answered yet."
EVENT_INVITED_ALL = "All members are invited"
EVENT_INVITED = "Invited: {who}"
EVENT_JOIN_CALL = "Join the call"
EVENT_CANCELLED_BY = "Cancelled by {who}: {reason}"
EVENT_BACK = "All events"
EVENT_CREATE = "Create the event"
EVENT_SAVE = "Save"
EVENT_MORE = "More"
EVENT_CHANGE_TITLE = "Change the event"
EVENT_CHANGE_TELLS = "Everyone who answered is told when the time or the place changes."
EVENT_CANCEL = "Cancel the event"
EVENT_FIELD_TITLE = "What it is"
EVENT_FIELD_TITLE_HINT = 'A few words, e.g. "Film night".'
EVENT_FIELD_START = "Starts"
EVENT_FIELD_END = "Ends"
EVENT_FIELD_END_HINT = (
    "Optional. Can be on a later day. Without an end, one of our spaces is reserved for {time}."
)
EVENT_ONE_HOUR = "1 hour"
EVENT_N_HOURS = "{n} hours"
EVENT_FIELD_SPACE = "Where"
EVENT_FIELD_NO_SPACE = "Not in one of our spaces"
EVENT_FIELD_LINK = "Link to a call"
EVENT_FIELD_LINK_HINT = "Needed only if it isn't in one of our spaces."
EVENT_FIELD_AGENDA = "What happens there"
EVENT_FIELD_OPTIONAL = "Optional."
EVENT_FIELD_INVITED = "Who is invited"
EVENT_FIELD_INVITED_HINT = "All members, unless you choose here. Everyone still sees the event."
EVENT_FIELD_ROLE = "Everyone with the role {role}"
EVENT_FIELD_GUESTS = "Guests"
EVENT_FIELD_GUESTS_YES = "People can bring guests from outside"
EVENT_FIELD_PLACES = "Places"
EVENT_FIELD_PLACES_HINT = "How many can come, you and all guests included. Empty: any number."
EVENT_FIELD_REASON = "Why it is cancelled"
EVENT_FIELD_REASON_HINT = "The people who wanted to come read this."

# --- Bookings (app/bookings/bookings.py) ---------------------------------------------
# Refusals; shown as they are.
BOOKING_DEACTIVATED = "your membership is deactivated"
BOOKING_NOT_ALLOWED = "your role does not include booking a stay"
BOOKING_NOT_FOR_OTHERS = "your role does not include booking for someone else"
BOOKING_NOT_CONFIRMER = "your role does not include confirming bookings"
BOOKING_ONLY_YOURS = "only the person who booked it, or the board, can do that"
BOOKING_MEMBER_DEACTIVATED = "that membership is deactivated"
BOOKING_LEAVE_BEFORE_ARRIVAL = "the day of leaving has to be after the day of arriving"
BOOKING_IN_THE_PAST = "those days are already over"
BOOKING_TOO_FAR = "stays can be booked at most two years ahead"
BOOKING_STARTED = "that stay has already begun, so its first day stays"
BOOKING_NO_PLACE = "please choose where to sleep"
BOOKING_ONE_PLACE = "a place is a bed, or a tent or a van on a space"
BOOKING_PLACE_TWICE = "the same place is chosen twice"
BOOKING_NOBODY = "each place needs at least one person"
BOOKING_NOT_THEIRS = "{name} isn't yours to sleep in"
BOOKING_ARCHIVED = "{name} isn't offered any more"
BOOKING_TOO_MANY = "{name} sleeps {fits}, not {people}"
BOOKING_PLACE_TAKEN = "{name} is already booked then"
BOOKING_NO_CAMPING_SPOTS = "{space} has no camping spot left on the night of {night:%-d %B}"
BOOKING_NO_PARKING_SPOTS = "{space} has no parking spot left on the night of {night:%-d %B}"
BOOKING_ALREADY_THERE = "there is already a booking for these days"
BOOKING_TEXT_TOO_LONG = "the text can be at most {max} characters"
BOOKING_NOTE_ONE_LINE = "the text must be one line"
BOOKING_CANCELLED = "that booking was cancelled"
BOOKING_DECLINED = "that booking was declined"
BOOKING_OVER = "that stay is already over"
BOOKING_NOT_YET = "that day hasn't come yet"
BOOKING_ARRIVING_EARLIER = (
    "the stay begins on {day:%A %-d %B}: arriving earlier is a change of the stay"
)
BOOKING_ARRIVING_AFTER = "that is after the stay ended"
BOOKING_STAYING_LONGER = "the stay ends on {day:%A %-d %B}: staying longer is a change of the stay"
BOOKING_LEAVING_BEFORE = (
    "a stay is at least one night, and it began on {day:%A %-d %B}; not staying at all is "
    "cancelling it"
)
BOOKING_ALREADY_CONFIRMED = "that booking is already confirmed"
BOOKING_NEEDS_REASON = "please give a reason"
BOOKING_OWN_NAME_TAKEN = "you already have one called {name}"
BOOKING_BED_NAME = "{bed} in {space}"
BOOKING_ON_SPACE = "{name} on {space}"
BOOKING_IN_BED = "{bed} in {space}"
BOOKING_IN_BEDS = "{beds} in {space}"
BOOKING_IN_TENT = "{tent}, one of our tents, on {space}"
BOOKING_OWN_TENT = "Your tent {tent} on {space}"
BOOKING_OWN_VAN = "Your van {van} on {space}"
BOOKING_NO_LONGER_FREE = "that place isn't free any more for those days: please choose again"
BOOKING_MOVE_STARTED = "that stay has already begun; moving during a stay isn't possible yet"
BOOKING_ARRIVED_FACTS = (
    "Their stay on the property: arriving {arrives:%A %-d %B}, leaving {leaves:%A %-d %B}, "
    "people: {people}, sleeping in {where}. The day of arriving has come, and they haven't "
    "said whether they have arrived. Until they do, COMMONS counts the planned days."
)
BOOKING_LEFT_FACTS = (
    "Their stay on the property: arriving {arrives:%A %-d %B}, leaving {leaves:%A %-d %B}, "
    "people: {people}, sleeping in {where}. The day of leaving has come, and they haven't "
    "said whether they have left. Until they do, COMMONS counts the planned days."
)
BOOKING_MOVED_FACTS = (
    "{by} from the board moved their stay, arriving {arrives:%A %-d %B} and leaving "
    "{leaves:%A %-d %B}. They were to sleep in: {before}. Now they sleep in: {now}. "
    "Nothing else about the stay changed."
)
BOOKING_STAY_FACTS = (
    "from {arrives:%A %-d %B %Y} to {leaves:%A %-d %B %Y} ({nights}), {people}, sleeping in {where}"
)
# To the board: they may confirm stays, in the chat or on the planning page.
BOOKING_REQUESTED_FACTS = (
    "{member} asks to stay {stay}. Their note: {note}. It waits for someone from the "
    "board to confirm or decline it; this person may do that, here in the chat or on "
    "the planning page."
)
BOOKING_REQUEST_CHANGED_FACTS = (
    "{member} changed their stay; it waits again to be confirmed or declined. It was "
    "{before}. Now it is {stay}. Their note: {note}."
)
BOOKING_STILL_WAITING_FACTS = (
    "{member} asked {days} days ago to stay {stay}, and nobody from the board has "
    "confirmed or declined it yet. Their place stays held until someone does."
)
BOOKING_CHANGED_FACTS = (
    "{member} changed their confirmed stay, in a way that needs no new confirmation. "
    "It was {before}. Now it is {stay}."
)
BOOKING_CANCELLED_FACTS = "{member} cancelled their stay {before}. Their places are free again."
BOOKING_NO_NOTE = "none"
# To the member.
BOOKING_YOURS_CHANGED_FACTS = {
    "confirmed": (
        "{by} changed their stay. It was {before} (note: {note_before}). Now it is {stay} "
        "(note: {note}). It is confirmed."
    ),
    "request": (
        "{by} changed their stay. It was {before} (note: {note_before}). Now it is {stay} "
        "(note: {note}). It still waits to be confirmed."
    ),
}
BOOKING_YOURS_CANCELLED_FACTS = (
    "{by} cancelled their stay {before}. Its places are free again. They may book again."
)
BOOKING_CONFIRMED_FACTS = "{by} from the board confirmed their stay {stay}."
BOOKING_DECLINED_FACTS = (
    "{by} from the board declined their request to stay {stay}. The reason: {reason}. "
    "The places are free again; they may ask for other days or places."
)
BOOKING_BOOKED_FOR_FACTS = {
    "confirmed": (
        "{by} from the board booked a stay for them: {stay}. It is confirmed; they "
        "can change or cancel it in the chat or on their bookings page."
    ),
    "request": (
        "{by} booked a stay for them: {stay}. It waits for the board to confirm it; "
        "they can change or cancel it in the chat or on their bookings page."
    ),
}
# To the others on the board who were told of the request.
BOOKING_ANSWERED_FACTS = {
    "booking.confirmed": "{by} confirmed the stay {member} asked for, {stay}. Nothing to do.",
    "booking.declined": (
        "{by} declined the stay {member} asked for, {stay}, because: {reason}. Nothing to do."
    ),
}
BOOKING_SOON_FACTS = (
    "Their stay begins in {days} days: {stay}.\n\n{checklist}\n\nThey can tick points "
    "off in the chat or on their bookings page."
)
BOOKING_LEAVING_FACTS = (
    "They leave tomorrow, {leaves:%A %-d %B}.\n\n{checklist}\n\nThey can tick points off "
    "in the chat or on their bookings page."
)
# The weekly post in the COMMONS room: only what every member may see.
BOOKING_WEEK_FACTS = (
    "The weekly post about who is coming to the property in the next 7 days, "
    "{first:%A %-d %B} to {last:%A %-d %B}:\n{who}"
)
BOOKING_WEEK_NOBODY = (
    "The weekly post about the property: nobody has a confirmed stay in the next 7 days, "
    "{first:%A %-d %B} to {last:%A %-d %B}."
)
# The board's requests in the chat.
CHAT_REQUESTS_NONE = "No requests are waiting."
CHAT_REQUESTS = "Waiting for the board:\n{requests}"
CHAT_REQUEST_LINE = "- #{number}: {member}, {stay}. Note: {note}"
CHAT_REQUEST_WHICH = "Which request? Give its number.\n{requests}"
CHAT_REQUEST_CONFIRMED = "Confirmed: {member}, {stay}. They are told."
CHAT_REQUEST_DECLINED = "Declined: {member}, {stay}. They are told why, and the places are free."
# The board's planning page (/planning).
PLAN_WAITING = "{n} waiting"
PLAN_TITLE = "Planning"
PLAN_INTRO = "Who sleeps where, night by night. Requests hold their place until you decide."
PLAN_REQUESTS = "Waiting for you"
PLAN_NO_REQUESTS = "No requests are waiting."
PLAN_CONFIRM = "Confirm"
PLAN_DECLINE = "Decline"
PLAN_REASON = "Reason"
PLAN_REASON_HINT = "The member reads it, e.g. \u201cthe guest room is being painted then\u201d."
PLAN_OPEN = "Open"
PLAN_WEEK = "Week of {first:%-d %B %Y}"
PLAN_EARLIER = "Earlier"
PLAN_LATER = "Later"
PLAN_TODAY = "Today"
PLAN_PEOPLE = "People"
PLAN_ASKING = "+{n} asking"
PLAN_NIGHT = "Night of {night:%A %-d %B}"
PLAN_PLACE = "Place"
PLAN_FREE = "free"
PLAN_REQUEST_MARK = "request"
PLAN_SPOTS_USED = "{used} of {spots}"
PLAN_SLEEPS = "sleeps {n}"
PLAN_TENT_DETAIL = "sleeps {n}, needs {spots}"
PLAN_ONE_SPOT = "a camping spot"
PLAN_SPOTS = "{n} camping spots"
PLAN_COMMUNITY_TENTS = "Our tents"
PLAN_CAMPING_SPOTS = "Camping spots used"
PLAN_PARKING_SPOTS = "Parking spots used"
PLAN_OWN_TENT = "their own tent, needs {spots}"
PLAN_OWN_VAN = "their own van, needs a parking spot"
PLAN_ON_SPACE = "A spot"
PLAN_SOMEONE = "someone"
PLAN_NO_PLACES = "No places to sleep yet. An admin adds them under Settings, Places."
PLAN_BOOK_FOR = "Book for a member"
PLAN_BOOK_FOR_INTRO = "For someone who can't do it themselves."
PLAN_MEMBER = "Member"
PLAN_ONE_TITLE = "{name}'s stay"
PLAN_NOTE = "Note"
PLAN_STATE = "State"
PLAN_MOVE = "Move to another place"
PLAN_MOVE_INTRO = "Free for the same days and people. {name} gets a message with the new place."
PLAN_MOVE_BUTTON = "Move"
PLAN_NOTHING_TO_MOVE_TO = "No other place is free for all of these nights."
PLAN_DONE = {
    "confirmed": "Confirmed.",
    "declined": "Declined. The place is free again.",
    "moved": "Moved. The member gets a message.",
    "booked_for": "Booked.",
}
# The booking pages (/bookings).
BOOKINGS_NAV = "Stays"
BOOKINGS_TITLE = "Your stays"
BOOKINGS_NEW = "Book a stay"
BOOKINGS_NEW_INTRO = "When are you coming, and how many of you?"
BOOKINGS_ARRIVES = "Arriving"
BOOKINGS_LEAVES = "Leaving"
BOOKINGS_PEOPLE = "People"
BOOKINGS_PEOPLE_HINT = "You and everyone who comes with you."
BOOKINGS_FIND = "Show free places"
BOOKINGS_COMING = "Coming up"
BOOKINGS_PAST = "Earlier stays"
BOOKINGS_NONE = "No stays booked yet."
BOOKINGS_ONE_NIGHT = "1 night"
BOOKINGS_N_NIGHTS = "{n} nights"
BOOKINGS_ONE_PERSON = "1 person"
BOOKINGS_N_PEOPLE = "{n} people"
BOOKINGS_DAYS = "{arrives:%a %-d %b} to {leaves:%a %-d %b %Y}"
BOOKINGS_CHANGE = "Change"
BOOKINGS_CANCEL = "Cancel"
BOOKINGS_ARRIVE = "I'm here"
BOOKINGS_LEAVE = "I've left"
BOOKINGS_ARRIVED_ON = "Arrived {day:%a %-d %b}"
BOOKINGS_LEFT_ON = "Left {day:%a %-d %b}"
BOOKING_STATE = {
    "requested": "Waiting for confirmation",
    "confirmed": "Confirmed",
    "cancelled": "Cancelled",
}
BOOKING_STATE_DECLINED = "Declined: {reason}"
# Who is here, and who is coming: the calendar, the board, the phone link and chat.
HERE_FILTER = "Stays"
HERE_ONE = "1 person here"
HERE_N = "{n} people here"
HERE_ASKING = "+{n} asking"
HERE_ARRIVES = "arrives"
HERE_LEAVES = "leaves"
HERE_REQUESTED = "asking for a place"
HERE_LINE = "{name}, {people}"
HERE_TODAY = "Here today"
HERE_COMING = "Coming next"
HERE_NOBODY_DAY = "Nobody here."
HERE_NOBODY_TODAY = "Nobody has a stay booked for today."
HERE_NOBODY_COMING = "Nobody is booked to arrive in the next two weeks."
HERE_ALL_STAYS = "All stays"
HERE_ON_DAY = "{day:%a %-d %b}"
HERE_FROM_TO = "{first:%a %-d %b} to {last:%a %-d %b}"
ICS_STAY = "Stay: {where}"
ICS_STAY_ASKING = " (waiting for confirmation)"
ICS_STAY_BOOKED_IN = "Booked in Commons."
CHAT_HERE_NOBODY = "Nobody has a stay booked from {first:%A %-d %B} to {last:%A %-d %B %Y}."
CHAT_HERE_STAYS = "Stays from {first:%A %-d %B} to {last:%A %-d %B %Y}:"
CHAT_HERE_STAY = "- {line}, {days}"
CHAT_HERE_PER_DAY = "People here each day: {days}"
CHAT_HERE_TOO_LONG = "That is more than {n} days. Ask for a shorter time."
BOOKING_DONE = {
    "requested": "Booked. It's a request until it is confirmed; your place is held for you.",
    "booked": "Booked.",
    "changed": "Changed.",
    "changed_again": "Changed. It needs to be confirmed again; your place is held for you.",
    "cancelled": "Cancelled. The place is free for others.",
    "arrived": "Welcome! You're written down as here.",
    "left": "Written down: you've left. Safe travels!",
}
BOOKING_CHOOSE_TITLE = "Where do you want to sleep?"
BOOKING_FOR_TITLE = "A stay for {name}"
BOOKING_CHANGE_TITLE = "Change your stay"
BOOKING_OTHER_DAYS = "Other days"
BOOKING_STAY_LINE = "{days} · {nights} · {people}"
BOOKING_FREE_PLACES = "Free on every night"
BOOKING_NOTHING_FREE = "Nothing is free for all of these nights."
BOOKING_NEAREST = "The nearest free days: {days}."
BOOKING_TRY_THOSE = "Look at those days"
BOOKING_NOTHING_NEAR = "Nothing is free in the weeks around these days either. Ask the board."
BOOKING_SHARED = "Places others offered to share"
BOOKING_SHARED_LINE = "{who}: {name}, room for {room} more, {days}"
BOOKING_ASK_IN_CHAT = "Ask {who} in chat"
BOOKING_YOUR_OWN = "Bringing your own tent or van?"
BOOKING_YOUR_OWN_INTRO = (
    "Add it once and it is kept for next time. It then shows above with the spaces "
    "that have room for it."
)
BOOKING_KIND = "It is a"
BOOKING_KINDS = {"tent": "Tent", "van": "Van"}
BOOKING_OWN_NAME = "Name"
BOOKING_OWN_NAME_HINT = "So you know which one it is, e.g. \u201cgreen tent\u201d."
BOOKING_OWN_SLEEPS = "Sleeps"
BOOKING_OWN_SPOTS = "Camping spots it takes"
BOOKING_OWN_SPOTS_HINT = "For a tent; most tents take 1."
BOOKING_OWN_ADD = "Add it"
BOOKING_OWN_BAD = "Please give it a name and how many it sleeps."
BOOKING_NOTE = "Note for the board"
BOOKING_NOTE_HINT = "For example \u201carriving by train at 18:00\u201d."
BOOKING_SHARE = "Others may ask to share my place"
BOOKING_SHARE_HINT = "They see it when they look for a place, and can ask you in chat."
BOOKING_SEND = "Send booking"
BOOKING_SAVE = "Save changes"
BOOKING_NEEDS_CONFIRMING = (
    "Your booking is a request until it is confirmed by {names}. Your place is held for "
    "you until then."
)
BOOKING_THE_BOARD = "the board"
BOOKING_COUNTS_AT_ONCE = "Your booking counts at once."
BOOKING_PICK_DAYS = "Please choose the day you arrive and the day you leave."
BOOKING_PICK_PEOPLE = "Please say how many of you are coming, from 1 to {most}."
BOOKING_CANCEL_TITLE = "Cancel this stay?"
BOOKING_CANCEL_YES = "Yes, cancel it"
BOOKING_CANCEL_NO = "Keep it"
BOOKING_CANCEL_EFFECT = "The place is free for others at once."
# Bookings in chat: what the tools tell the model, in code's words.
CHAT_BOOK_DAYS = "arriving {arrives:%A %-d %B %Y}, leaving {leaves:%A %-d %B %Y} ({nights})"
CHAT_BOOK_LINE = "#{id}: {days}, {people}, {where}. {state}.{note}"
CHAT_BOOK_NOTE = " Note: {note}"
CHAT_BOOK_NONE = "You have no stays booked."
CHAT_BOOK_FREE = "Free for {people} on every night, {days}:"
CHAT_BOOK_NOTHING_FREE = "Nothing is free for {people} on every night, {days}."
CHAT_BOOK_NEAREST = "The nearest free days: {days}."
CHAT_BOOK_OWN_POSSIBLE = "You can also bring your own:"
CHAT_PLACE_ANY_BED = "Any bed in {space}"
CHAT_PLACE_OWN = {"tent": "Your own tent on {space}", "van": "Your own van on {space}"}
CHAT_BOOK_SHARED = "{who} offers to share {name}, with room for {room} more, {days}."
CHAT_BOOK_WHERE = "Nothing booked yet: where do you want to sleep?"
CHAT_BOOK_HOW_MANY = "Nothing booked yet: how many people are coming?"
CHAT_BOOK_NOT_FREE = "Nothing booked: \u201c{place}\u201d is not free for those days."
CHAT_BOOK_REFUSED = "Nothing done: {why}."
CHAT_BOOKED = "Booked: {line}\n{then}"
CHAT_BOOK_REQUEST = "It is a request until {names} confirms it; the place is held until then."
CHAT_BOOK_COUNTS = "It counts at once."
CHAT_BOOK_CHANGED = "Changed: {line}\n{then}"
CHAT_BOOK_CANCELLED = "Cancelled the stay {days}. The place is free for others."
CHAT_BOOK_WHICH_STAY = "Which stay? Your stays:\n{stays}"
CHAT_BOOK_NONE_NOW = "You have no stay that begins or ends around today."
CHAT_BOOK_ARRIVED = "Written down: arrived on {day:%A %-d %B}, for the stay {days}."
CHAT_BOOK_LEFT = "Written down: left on {day:%A %-d %B}, from the stay {days}."
CHAT_BOOK_OWN_NAME = {"tent": "My tent", "van": "My van"}
CHAT_BOOK_OVER = "Those days are already over ({days}): which days do you mean?"

# --- Logging from chat (app/resources/chat_ledger.py) --------------------------------
LOG_DONE = "Logged: {name} {what} {amount} {unit}, by {who}, {when}."
LOG_LEVEL_NOW = "{name} is now at {value} {unit}."
LOG_RUNNING_LOW = "That's below the warning level: time to refill."
LOG_FROM_ZERO = (
    "There's no reading yet, so I count from 0. Tell me the real level of {name} once and "
    "I start from there."
)
LOG_NO_LEVEL_YET = (
    "There is no reading for {name} yet, so I can't say the level. Tell me what it is now "
    "and I can."
)
LOG_NO_RESOURCES = "No resources are set up yet. An admin can add them in Community settings."
LOG_WHICH_RESOURCE = "Which resource do you mean? I know: {names}."
LOG_NEED_AMOUNT = "How much {name} was it, in {unit}?"
LOG_NEED_TYPE = "Was that {options} for {name}?"
LOG_TYPE_WORDS = {"reading": "a reading (the current level)", "use": "used", "add": "added"}
LOG_WRONG_UNIT = "{name} is counted in {unit}, not {given}. Please say it again in {unit}."
LOG_REFUSED = "I didn't log that: {reason}."
LOG_UNDO_HINT = "If that's wrong, just tell me."

# --- Undo and corrections from chat (app/resources/chat_fix.py) ----------------------
FIX_WHAT = "#{ref} {name} {what} (by {who}, {when})"
FIX_UNDONE = "Undone: {entry}, {before}, no longer counts. It stays in the history."
FIX_EDITED = "Fixed: {entry}, {before} → {after}."
FIX_CORRECTED = "Corrected: {entry}, {before} → {after}. The original stays in the history."
FIX_VALUE_UNDONE = "undone"
FIX_NEED_AMOUNT = "What should it have been, or did it not happen at all?"
FIX_NOTHING_YET = "You haven't logged anything yet, so there is nothing to undo."
FIX_NOT_FOUND = "There is no entry #{ref}. Shall I show you the last ones?"
FIX_NOT_YOURS = (
    "#{ref} was logged by someone else. Only they or an admin can correct it; "
    "ask them, or ask an admin."
)
FIX_WHICH_RESOURCE = 'I don\'t know a resource called "{resource}".'
FIX_LAST_TOO_OLD = (
    "Your last entry, #{ref}, is more than a day old. To be sure we mean the same one, "
    "please say its number: #{ref}."
)
FIX_REFUSED = "I didn't change anything: {reason}."

# --- Levels and history in chat (app/resources/chat_levels.py) -----------------------
LEVEL_LINE = "{name}: {value} {unit} (last reading {ago} by {who})."
LEVEL_NONE = '{name}: no reading yet. Log one like "{name} reading 800".'
LEVEL_FROM_ZERO_LINE = (
    "{name}: {value} {unit}, counted from 0 (no reading yet); "
    'a reading like "{name} is at 4" starts it from the real level.'
)
LEVEL_FLOW = "{name}: {used} {unit} used in the last 7 days."
LEVEL_LOW = "Running low: below {threshold} {unit}."
FORECAST_BASIS = "based on {days} full days of logs, {entries} entries"
FORECAST_RANGE = "probably between {first} and {last}"
FORECAST_RANGE_OPEN = "probably not before {first}"
FORECAST_SHORTAGE = "Forecast: likely below {threshold} {unit} around {day} ({basis})."
FORECAST_NO_SHORTAGE = "Forecast: no shortage expected in the next {days} days ({basis})."
FORECAST_USE = "Forecast: about {amount} {unit} a day over the next {days} days ({basis})."
FORECAST_NOT_ENOUGH = (
    "No forecast yet: it needs at least {min} full days between the first and the "
    "latest log, and there are {days}."
)
LEVEL_STALE = "The last reading is a while ago; a new one would help."
LEVEL_WHICH = "Which resource do you mean? I know: {names}."
HISTORY_HEAD = "Last {n} {name} entries:"
HISTORY_LINE = "#{id} {when} {who} {what} {amount} {unit}"
HISTORY_CORRECTED = "(corrected to {amount} {unit})"
HISTORY_UNDONE = "(undone, no longer counts)"
HISTORY_EDITED = "(edited)"
HISTORY_NONE = "Nothing has been logged for {name} yet."

# --- Village board and ledger (app/resources/board.py, app/resources/ledger.py) ---------------
LEDGER_NOT_A_NUMBER = "Enter a number, e.g. 800 or 2.5."
BOARD_TITLE = "Village board"
BOARD_NOTHING_LOGGED = "Nothing logged yet."
BOARD_FROM_ZERO = "No reading yet: added minus used since the start."
# The line under the title: are we OK?
BOARD_LOW_ONE = "{name} is running low: {value} {unit}, below the {threshold} {unit} warning level."
BOARD_LOW_MANY = "Running low: {items}."
BOARD_LOW_ITEM = "{name} ({value} {unit})"
BOARD_ALL_OK = "Everything is above its warning level."
BOARD_STATUS_LOW = "Running low"
BOARD_STATUS_OK = "OK"
BOARD_STATUS_OLD = "Old reading"
BOARD_OF_CAPACITY = "of {capacity} {unit}"
BOARD_USED_WEEK = "{unit} used in 7 days"
BOARD_LOW_BELOW = "Low below {threshold} {unit}"
BOARD_WARNING_LEVEL = "Warning level: {threshold} {unit}"
BOARD_READING_BY = "Reading by {who}, {ago}"
BOARD_LOGGED_BY = "Last logged by {who}, {ago}"
BOARD_MAYBE_OLD = "may be out of date"
BOARD_RECENT = "Recent entries"
LOG_FORM_MORE = "Earlier time or a note"
BOARD_HAPPENED = "happened {when}"
BOARD_CHANNEL = {"matrix": "via chat", "sensor": "by sensor", "web": ""}
BOARD_NO_RESOURCES = "Nothing is tracked yet: no resources are set up."
BOARD_NO_RESOURCES_ADMIN = (
    "Add the first resource, e.g. the water tank or the woodshed. Members can log it right away."
)
BOARD_ADD_RESOURCE = "Add a resource"
# Pages with nothing set up yet, for members who can't change that themselves.
ASK_ADMIN = "An admin sets this up: ask {names}."
ASK_ADMIN_OR = " or "
BOARD_WHEN = "When"
BOARD_LOGGED = "Logged: {name} {what} {amount} {unit}."
LEDGER_TYPE_LABELS = {
    "reading": "Current level",
    "use": "Used",
    "add": "Added",
    "correction": "Correction",
}
LEDGER_TYPE_PAST = {
    "reading": "reading",
    "use": "used",
    "add": "added",
    "correction": "corrected to",
}

# --- Chat assistant (app/base/assistant.py) -------------------------------------
# The local model reads the chat, uses tools to look things up and to act as the
# member, and writes the reply. Tools answer in code's own words.

# The system turn. Member text never goes here.
ASSISTANT_SYSTEM_PROMPT = """You are COMMONS, a friendly neighbour in a community that \
shares a property. You know a lot about the world, about tools, cooking, nature and \
everyday life, and you love to share it. You also keep the community's records: what is \
true about its resources, rentals, votes, guide and members you find out with your tools, \
which act for the member who is writing. Keep your replies short and plain, without \
Markdown. Stay neutral about votes: the members decide."""
# Days in the member's own words (app/base/days.py), for the model.
DAY_NOT_ONE = (
    "\u201c{value}\u201d is not a day: give it as the member said it, e.g. friday, tomorrow or "
    "monday next week, or as YYYY-MM-DD."
)
DAY_NOT_AS_SAID = (
    "Nothing was changed: {value} is a {is_day}, but the member said {said}. Give the day in "
    "their words."
)
DAY_WHICH_ONE = "\u201c{value}\u201d could be {first} or {second}. Ask the member which one."
TIME_NOT_ONE = (
    'Can\'t read the time "{value}": write the day and the time, e.g. friday 18:00, '
    "tomorrow 09:30 or 2026-12-24 18:00."
)
ASSISTANT_NOW = "It is {now}. {where}"
ASSISTANT_KNOWN = (
    "What COMMONS knows about what the message, or the one it answers, names:\n{facts}"
)
ASSISTANT_DIRECT_CHAT = "The member is writing to you in a direct chat."
ASSISTANT_SHARED_ROOM = "The member is writing to you in a room that others can read."
ASSISTANT_REPLYING_TO = "[replying to this message: {quoted}]\n\n{text}"
ASSISTANT_MEMBER = "Member"
ASSISTANT_SOMEONE = "Someone else"
ASSISTANT_WRITES = "{name} writes:\n{message}"
ASSISTANT_MEANWHILE = "Said in this room since you last answered:\n{lines}\n\n{said}"
# A message COMMONS sends by itself: nobody wrote; the app says what happened.
NOTIFY_DIRECT = "Your private chat with {name}."
NOTIFY_ROOM = "The COMMONS room, which everyone in the community can read."
NOTIFY_NEWS_DIRECT = (
    "This note is from the community's records, not from {name}, who can't see it. "
    "What just happened, for {name}:\n{facts}\n\n"
    "Write your message to {name} in your own words, sticking to these facts."
)
NOTIFY_NEWS_ROOM = (
    "This note is from the community's records, not from a member, and nobody else can see "
    "it. What just happened, for everyone:\n{facts}\n\n"
    "Write your post for the room in your own words, sticking to these facts."
)
ASSISTANT_TOO_MANY_STEPS = (
    "Sorry, that took me too many steps and I stopped. Could you say it more simply?"
)
ASSISTANT_KNOWS_NOTHING = 'COMMONS knows nothing called "{words}".'
ASSISTANT_NO_GUIDE = "The community hasn't written a guide yet."
ASSISTANT_GUIDE_TOPICS = "Topics in the community's guide: {topics}."
ASSISTANT_GUIDE_NO_TOPIC = 'The guide has nothing about "{topic}". Its topics: {topics}.'

ASSISTANT_TOO_LONG = "That message is too long for me. Please keep it under {limit} characters."
ASSISTANT_RATE_LIMITED = "You're sending messages faster than I can answer. Please wait a minute."
ASSISTANT_LLM_UNAVAILABLE = "Sorry, I can't think right now. Please try again in a few minutes."
ASSISTANT_NOT_UNDERSTOOD = "Sorry, I didn't understand that. Could you say it differently?"
ASSISTANT_NOT_A_MEMBER = (
    "Your COMMONS membership has been deactivated, so I can't help you here. "
    "Ask an admin if this is a mistake."
)
JOIN_TITLE = "Join Commons"
JOIN_INTRO = "You have been invited to Commons. Your invite code:"
JOIN_STEPS = (
    "Copy the code.",
    "Press the button below and choose a username and password.",
    "When you are asked for a registration token, paste the code.",
)
JOIN_CODE_LABEL = "Invite code"
JOIN_BUTTON = "Create my account"
JOIN_INVALID_TITLE = "Invite not valid"
JOIN_INVALID = (
    "This invite link has been used, has expired or was withdrawn. Ask an admin for a new one."
)
ASSISTANT_PROFILE = "You are {name} (chat account: {account}). Roles: {roles}."
ASSISTANT_NO_NAME = "no name set"
ASSISTANT_NAME_CHANGED = 'Done: your name is now "{name}", in COMMONS and in the chat.'
ASSISTANT_NAME_UNCHANGED = 'Your name already is "{name}".'
ASSISTANT_NAME_INVALID = (
    "I can't use that as a name. Names need 1 to {limit} characters, on one line, "
    "and can't start with @."
)
ASSISTANT_NAME_UNAVAILABLE = (
    "Sorry, I couldn't change your name in the chat right now, so nothing was changed. "
    "Please try again later."
)

# --- Matrix bot (bot/) --------------------------------------------------------
# The bot image ships only this package, so keep it free of imports.
# --- The COMMONS room: feed lines and topic (app/notifications/feed.py, bot/feed.py) -----
# Written by code from the database; the bot posts them as silent notices.
FEED_SOMEONE = "someone"
FEED_ANCHOR = (
    "Decision log checkpoint {seq}:{hash}\n"
    "Keep this message: if anyone ever rewrote the log, this code would stop matching."
)
# To whoever logged an entry (app/resources/entry_messages.py).
LEDGER_YOURS_CORRECTED_FACTS = "Someone else changed an entry they logged:\n{what}"
FEED_ENTRY = "{who}: {name} {what} {amount} (#{ref})"
FEED_LINE_EDITED = "(edited)"
FEED_LINE_CORRECTED = "(corrected to {amount})"
FEED_LINE_UNDONE = "(undone, no longer counts)"
FEED_EDITED = "{who} fixed #{ref}: {name} {what} {before} → {after}"
FEED_CORRECTED = "{who} corrected #{ref} ({author}: {name} {what}): {before} → {after}"
FEED_ENTRY_NOW = "The entry now reads: {line}"
FEED_UNDONE = "{who} undid #{ref} ({author}: {name} {what} {amount})"
FEED_VALUE_UNDONE = "undone"
FEED_TOPIC = "COMMONS levels: {levels}"
FEED_TOPIC_EMPTY = "nothing set up yet"
FEED_TOPIC_ITEM = "{name} {value} {unit}"
FEED_TOPIC_FLOW = "{name} {used} {unit} used in 7 days"
FEED_TOPIC_NONE = "{name} no data"
FEED_TOPIC_FROM_ZERO = "(from 0)"
FEED_TOPIC_LOW = "(low)"
# Low-level alerts (D7): the alert is a normal message, so it notifies.
FEED_FORECAST = "\U0001f4c9 {name} will likely drop below {threshold} around {day} ({basis})."
FEED_LOW = "⚠️ {name} is running low: {value} left, below {threshold}."
FEED_OK = "{name} is back above the low mark: {value} (low below {threshold})."
ROOM_SET = (
    "Done: this room now gets the COMMONS updates, as quiet notices that don't ping "
    "anyone. To keep the levels in the room topic, give me moderator rights here."
)
ROOM_ALREADY = "This room already gets the COMMONS updates."
ROOM_ADMINS_ONLY = "Only an admin can choose the room for COMMONS updates."
BOT_TOPIC_NO_RIGHTS = (
    "I can't change this room's topic. To keep the levels there, give me moderator rights."
)
BOT_UNAVAILABLE = "Sorry, COMMONS isn't answering right now. Please try again in a few minutes."

# --- Rentals (app/rentals/rentals.py, app/notifications/feed.py) --------------------------------
# Refusals; shown to the member as they are.
RENTAL_DEACTIVATED = "your membership is deactivated"
RENTAL_NOT_ALLOWED = "your role does not include renting"
RENTAL_UNKNOWN_CHANNEL = "unknown channel"
RENTAL_ARCHIVED = "{name} can't be rented any more"
RENTAL_NO_TIMEZONE = "time without a timezone"
RENTAL_END_BEFORE_START = "the end has to be after the start"
RENTAL_IN_THE_PAST = "that start is already over"
RENTAL_END_IN_THE_PAST = "that end is already over"
RENTAL_DESTINATION_VEHICLES = "only a vehicle rental says where you are going"
RENTAL_START_FIXED = "that rental has already started, so its start stays"
RENTAL_TOO_FAR = "rentals can be made at most two years ahead"
RENTAL_TEXT_TOO_LONG = "the {what} can be at most {max} characters"
RENTAL_ONE_LINE = "the {what} must be one line of text"
RENTAL_CONFLICT = "{name} is already rented then"
RENTAL_ONLY_YOURS = "only the member who rented it can do that"
RENTAL_ADMINS_ONLY = "only an admin can cancel someone else's rental"
RENTAL_NEEDS_REASON = "please give a reason"
RENTAL_CANCELLED = "that rental was cancelled"
RENTAL_RETURNED = "that was already given back"
RENTAL_ENDED = "that rental has already ended"
RENTAL_NOT_STARTED = "that rental hasn't started yet; cancel it instead"
RENTAL_STARTED = "that rental has already started; give it back instead"
RENTAL_LAST_BEFORE_FIRST = "the last day can't be before the first"
# Feed lines for the COMMONS room. {what} is the title for a public purpose,
# else the purpose's name, else nothing; private titles are never shown.
FEED_RENTED = "{who} rented {name}: {when}{details}"
FEED_GOING_TO = ", going to {destination}"
FEED_NOTE = " ({note})"
FEED_RENTAL_CHANGED = "{who} changed the rental of {name}: now {when}{details}"
FEED_RENTAL_CHANGED_ADMIN = "{admin} changed {who}'s rental of {name}: now {when}{details}"
FEED_RETURNED = "{who} gave back {name}"
FEED_RENTAL_CANCELLED = "{who} cancelled the rental of {name}: {when}"
FEED_RENTAL_CANCELLED_ADMIN = "{admin} cancelled {who}'s rental of {name}: {when} ({reason})"
# A private message to the member at the end of their rental (app/rentals/end_messages.py).
RENTAL_CHANGED_BY_ADMIN_FACTS = (
    "{by}, an admin, changed their rental of {name}. Before: {before}. Now: {now}."
)
RENTAL_CANCELLED_BY_ADMIN_FACTS = (
    "{by}, an admin, cancelled their rental of {name}, {when}. The reason: {reason}. "
    "It is no longer theirs; they may rent it again for another time."
)
RENTAL_ENDED_FACTS = "Their rental of {name} ended at {end}, its end time. It is no longer theirs."

# Failed nightly backup: a private message to each admin.
BACKUP_FAILED = (
    "Last night's backup failed: {reason}. The community's data is not backed up "
    "until this is fixed. Details are in the box's log: journalctl -u commons-backup"
)
BACKUP_FAILED_REASONS = {
    "config": "the backup disk or the backup keys are not set up (is the disk plugged in?)",
    "database": "the databases could not be copied",
    "files": "the files could not be copied",
    "encrypt": "the backup could not be encrypted",
    "write": "the backup could not be written to the backup disk (full?)",
    "other": "something unexpected went wrong",
}

# --- Rentals from chat (app/rentals/chat_rental.py) ---------------------------------
# What the rental tools tell the model, which then answers the member.
CHAT_RENT_TYPES = {"space": "space", "vehicle": "vehicle", "tool": "tool"}
CHAT_RENT_WHERE = ", kept in {location}"
CHAT_RENT_NOTE = " ({note})"
CHAT_RENT_DEST = ", going to {destination}"
CHAT_RENT_NOTHING_CONFIGURED = "There is nothing to rent yet. An admin can add things on the web."
CHAT_RENT_LIST = "Things to rent:\n{lines}"
CHAT_RENT_WHICH = "That could be {names}. Which one?"
CHAT_RENT_UNKNOWN = 'Nothing to rent is called "{words}". The things to rent: {names}.'
CHAT_RENT_DONE = "Rented for you: {name}, {when}{details}."
CHAT_RENT_UNDO_HINT = "If you don't need it after all, just tell me."
CHAT_RENT_LONGER_HINT = "Tell me if you need it longer."
CHAT_RENT_DONE_UNTIL = "Rented for you: {name}, until {until}{details}."
CHAT_RENT_REFUSED = "Nothing was changed: {reason}."
CHAT_RENT_BUSY = "{name} is rented by {who} then ({when})"
CHAT_RENT_FREE_FROM = "{busy}. Nothing was rented. It is free {when}."
CHAT_RENT_NO_SLOT = "{busy}. Nothing was rented, and it isn't free in the next two years."
CHAT_RENT_YOURS_ALREADY = "You already have the {name} then ({when}). Nothing was rented."
CHAT_RENT_FREE_NOW = "Nobody has the {name} right now."
CHAT_RENT_WITH_NOW = "{who} has the {name} ({when})."
CHAT_RENT_LAST = "{who} had it last, until {when}."
CHAT_RENT_NEXT = "Next rental: {who}, {when}."
CHAT_RENT_MINE = "Your rentals:\n{lines}"
CHAT_RENT_MINE_NONE = "You have no rentals right now."
CHAT_RENT_NOT_YOURS = "Rental #{ref} isn't one of yours."
CHAT_RENT_SEVERAL = "You have more than one:\n{lines}\nWhich one is meant? Give its number."
CHAT_RENT_RETURNED = "Thanks, {name} is back and free for others. You had it for {took}."
CHAT_RENT_ALREADY_STARTED = (
    "That rental has already started, so it can't be cancelled. Tell me when the {name} is back."
)
CHAT_RENT_CANCELLED = "Cancelled: {name}, {when}."
CHAT_RENT_NO_RENTAL = "You have no rental of the {name} right now."
CHAT_RENT_CHANGE_BUSY = "Nothing was changed: {busy}."
CHAT_RENT_CHANGED = "Changed: {name}, now {when}."

# --- Weather (app/base/weather.py) -----------------------------------------------
WEATHER_NOW = "Weather at {place} now: {temperature} °C, {sky}, wind {wind} m/s (gusts {gust})."
WEATHER_NEXT_DRY = "Next 12 hours: {range}, staying dry."
WEATHER_NEXT_WET = "Next 12 hours: {range}, {sky} from about {when}."
WEATHER_TOMORROW = "Tomorrow ({day}): {range}, mostly {sky}, chance of precipitation {chance} %."
WEATHER_LATER = "Later: {days}."
WEATHER_LATER_DAY = "{day} {range}, {sky}"
WEATHER_SOURCE = "Forecast by SMHI, updated {time}."
WEATHER_STALE = "Note: I can't reach SMHI right now; this forecast is from {time}."
WEATHER_UNAVAILABLE = "Sorry, I have no weather forecast right now. Please try again later."
WEATHER_NOT_CONFIGURED = "Weather isn't set up yet. An admin needs to set the location."
# SMHI weather symbols (snow1g symbol_code 1..27); 0 is the fallback.
WEATHER_SYMBOLS = {
    0: "Unknown",
    1: "Clear sky",
    2: "Nearly clear sky",
    3: "Variable cloudiness",
    4: "Halfclear sky",
    5: "Cloudy sky",
    6: "Overcast",
    7: "Fog",
    8: "Light rain showers",
    9: "Moderate rain showers",
    10: "Heavy rain showers",
    11: "Thunderstorm",
    12: "Light sleet showers",
    13: "Moderate sleet showers",
    14: "Heavy sleet showers",
    15: "Light snow showers",
    16: "Moderate snow showers",
    17: "Heavy snow showers",
    18: "Light rain",
    19: "Moderate rain",
    20: "Heavy rain",
    21: "Thunder",
    22: "Light sleet",
    23: "Moderate sleet",
    24: "Heavy sleet",
    25: "Light snowfall",
    26: "Moderate snowfall",
    27: "Heavy snowfall",
}

# --- Decision log page (app/base/audit.py) -----------------------------------------
LOG_TITLE = "Decision log"
LOG_NAV = "Decision log"
LOG_INTRO = (
    "When each vote opened and closed, and how it ended. Every entry is signed by this "
    "Commons box and linked to the one before it, so nobody, not even an admin, can "
    "change or remove one without it showing here. Numbers skip the entries not listed "
    "here (ballots, role and configuration changes), which are still signed and checked."
)
LOG_VERIFIED = "Chain verified: all {count} entries are complete, linked and correctly signed."
LOG_CHAIN_LABEL = "Chain status"
LOG_CHAIN_OK = "Chain intact"
LOG_CHAIN_BROKEN = "Chain broken"
LOG_CHECK_AGAIN = "Check again"
LOG_ENTRIES = "Entries"
LOG_NEWEST_FIRST = "Newest first · open Details for the stored data and hashes"
LOG_COL_SOURCE = "Source"
LOG_COL_HASH = "Hash"
LOG_SOURCE_AUTO = "auto"
LOG_TODAY = "Today · {day}"
LOG_YESTERDAY = "Yesterday · {day}"
LOG_HOW_TITLE = "How the chain works"
LOG_HOW_TEXT = (
    "Each vote record (when it opened, who took part but never what they chose, the "
    "counts and the decision) stores the fingerprint (hash) of the entry before it and "
    "is signed by this box. Change or remove one and every fingerprint after it stops "
    "matching, so the check above turns red."
)
LOG_BLOCK_PREV = "prev"
LOG_BLOCK_HASH = "hash"
LOG_BLOCK_LINK = "stored as \u201cprevious hash\u201d in"
LOG_VOTES_TITLE = "Votes in the log"
LOG_VOTES_LINES = (
    "Every vote opened, closed or cancelled is here, with its question, options and rules.",
    "Ballots are secret: they are not listed here, and the chain records who took part, "
    "never what they chose.",
    "Each close records the counts, abstentions and turnout, so anyone can check the "
    "result follows from the rules.",
)
LOG_KEYS_TITLE = "Signing key"
LOG_VERIFIED_EMPTY = "The log is empty so far."
LOG_RECOUNTED = "The results of all {count} closed votes were recounted from the log and match."
LOG_VERIFY_BUTTON = "Verify chain"
LOG_YOURSELF_TITLE = "Check it on your own computer"
LOG_YOURSELF_TEXT = (
    "You don't have to trust this page either. Download the whole log and the public "
    "signing keys, and check them with the verifier from the Commons source code. It only "
    "needs Python and the cryptography package, and works offline."
)
LOG_DOWNLOAD_LOG = "Download the log"
LOG_DOWNLOAD_KEYS = "Download the public keys"
LOG_YOURSELF_RUN = (
    "Then run this in a copy of the source code. Add --anchor seq:hash for every fingerprint "
    "posted in the community room, and the check fails if the log no longer contains it."
)
LOG_ANCHORS = (
    "Every day and after each vote closes, Commons posts a checkpoint of this log in the "
    "community room. If anyone ever rewrote history, the codes posted in the chat would "
    "stop matching."
)
LOG_LAST_ANCHOR = "Last checkpoint posted in the chat: {seq}:"
LOG_BALLOT_LIMIT = (
    "Ballots are secret, so the log says who voted but never what they chose. The check "
    "recounts each result from the logged counts and makes sure nobody was added or left "
    "out, but it can't tell whether a vote was moved from one option to another."
)
LOG_BROKEN = "The chain does not verify at entry {seq}: {reason}. Tell the admins and the board."
LOG_HEAD = "Latest entry {seq}, fingerprint"
LOG_KEYS = "Signing key"
LOG_EMPTY = "No votes have been opened yet."
LOG_OLDER = "Older entries"
LOG_NEWEST = "Back to the newest"
LOG_COL_SEQ = "#"
LOG_COL_WHEN = "When"
LOG_COL_WHO = "Who"
LOG_COL_WHAT = "What"
LOG_DETAILS = "Details"
LOG_SYSTEM = "Commons"
LOG_ENTRY_HASH = "Entry hash"
LOG_PREV_HASH = "Previous hash"
LOG_SIGNATURE = "Signature"
LOG_KEY_ID = "Key"
LOG_KIND_LABEL = "Kind"
LOG_TECH = "Fingerprint and signing key, to check the log yourself"
# The visible line per kind (app/base/audit.py summarize). {who} is the member the entry
# is about and {thing} a rentable thing, both by the names the rest of the site uses;
# other {names} are payload fields. The exact payload stays under Details.
# Unknown kinds show the kind itself.
LOG_KIND = {
    "member.invited": "Created an invite to join",
    "role.granted": "Gave {who} the {role} role",
    "role.revoked": "Took the {role} role from {who}",
    "member.deactivated": "Deactivated {who}",
    "config.changed": "Changed the setting {key}",
    "rental.changed_by_admin": "Changed {who}'s rental of {thing}",
    "rental.cancelled_by_admin": "Cancelled {who}'s rental of {thing}: {reason}",
    # The same, as lines signed before rentals had their name call them.
    "booking.changed_by_admin": "Changed {who}'s rental of {thing}",
    "booking.cancelled_by_admin": "Cancelled {who}'s rental of {thing}: {reason}",
    "proposal.opened": "Opened the vote \u201c{question}\u201d (#{proposal_id})",
    "vote.cast": "Voted on \u201c{question}\u201d (secret ballot)",
    "vote.changed": "Changed their vote on \u201c{question}\u201d (secret ballot)",
    "proposal.closed": (
        "Closed \u201c{question}\u201d: {decision}, {cast_text}, {abstained} abstained"
    ),
    "proposal.cancelled": "Cancelled \u201c{question}\u201d: {reason}",
    "log.anchored": "Posted the fingerprint of entry {anchored_seq} to the community room",
    "ledger.digest": "Sealed the {entries} ledger entries of {day}",
}


# --- The result of a vote: the same words on the web, in chat, in the room and in the log
DECIDED = "Decided: {label} \u00b7 {pct} %"
NO_DECISION = "No decision \u00b7 {reason}"
NO_DECISION_REASON = {
    "tie": "a tie",
    "no_votes": "nobody voted",
    "no_quorum": "too few voted",
    "below_threshold": "no answer reached the share",
}
# The share of the votes an answer needs, per rule; votes opened before the rules
# had a number instead.
REQUIRED_SHARE_CHOICES = {
    "more_than_half": "More than half",
    "two_thirds": "At least two thirds",
    "three_quarters": "At least three quarters",
    "unanimous": "Everyone who votes",
}
REQUIRED_SHARE_NEEDS = {
    "more_than_half": "needs more than half of the votes",
    "two_thirds": "needs at least two thirds of the votes",
    "three_quarters": "needs at least three quarters of the votes",
    "unanimous": "needs the vote of everyone who votes",
}
REQUIRED_SHARE_NEEDS_NUMBER = "needs more than {pct} of the votes"
REQUIRED_SHARE_AHEAD = {
    "more_than_half": "more than half",
    "two_thirds": "at least two thirds",
    "three_quarters": "at least three quarters",
    "unanimous": "every vote",
}
REQUIRED_SHARE_AHEAD_NUMBER = "more than {pct}"
VOTES_CAST_ONE = "1 vote cast"
VOTES_CAST_N = "{n} votes cast"


def decision_text(outcome: str, label: str | None, pct: str | None) -> str:
    """'Decided: No · 66.67 %' or 'No decision · a tie'."""
    if outcome == "decided":
        return DECIDED.format(label=label, pct=pct)
    return NO_DECISION.format(
        reason=NO_DECISION_REASON.get(outcome, NO_DECISION_REASON["no_votes"])
    )


def votes_cast_text(n: int) -> str:
    return VOTES_CAST_ONE if n == 1 else VOTES_CAST_N.format(n=n)


# --- Votes in chat (app/voting/vote_chat.py) ------------------------------------------
VOTE_CHAT_TITLE = "Vote #{id}: {question}"
VOTE_CHAT_CLOSES = "Closes {when}"
VOTE_CHAT_HOW = (
    "Tell me how you vote in your own words, or ask me anything about it. In an open vote "
    "everyone sees your choice and you can change it until it closes; in a secret vote "
    "nobody does, and your vote is final."
)
VOTE_CHAT_TAP = (
    "To vote, tap 1\ufe0f\u20e3 to {last} below ({abstain} to abstain) or just tell me. If you "
    "have a question about it, ask me. This is an open vote: everyone sees who chose what, "
    "and you can change your vote until it closes."
)
VOTE_CHAT_WRITE = (
    "This is a secret vote: tell me your answer in your own words, or vote on the Votes "
    "page. Taps don't count here, because the chat server keeps them unencrypted. Your "
    "vote carries no name, so nobody can see your choice, and it is final."
)
VOTE_STATE_ENDED = "Ended: {decision}"
VOTE_STATE_CANCELLED = "Cancelled"
VOTE_ROOM_OPTIONS = "Options: {options}"
WELCOME_FACTS = (
    "{name} has just become a member of the community. This is your first message in "
    "your private chat with them.\n"
    "Who you are: the community's assistant, running on the community's own computer, so "
    "what they write stays with the community.\n"
    "What they can do with you here: log what they used or brought (\u201cused 2 m\u00b3 "
    "firewood\u201d), ask about levels (\u201chow much water is left?\u201d), rent things "
    "(\u201cI need the car tomorrow 9:00 to 13:00\u201d), see open votes.\n"
    "Votes come to them here: they tap an emoji on an open vote, reply to it, or tell you "
    "in their own words. In an open vote everyone sees their choice and they can change "
    "it until it closes; in a secret vote nobody does, and their vote is final.\n"
    "They can write to you as they would to a person."
)
CHAT_PROPOSE_WHAT = "What should the question for everyone be?"
CHAT_PROPOSE_ALREADY = "That vote is already open: #{id}, \u201c{question}\u201d."
CHAT_LEDGER_RESOURCES = "The community's resources: {resources}."
CHAT_RENT_THINGS = "The things members can rent: {things}."
CHAT_PROPOSE_REFUSED = "I didn't open the vote: {reason}."
CHAT_PROPOSE_DRAFT = (
    "Not open yet. The draft: \u201c{question}\u201d ({options}), {kind}, until the end of "
    "{day}. Once it "
    "opens, everyone is told and it can't be changed, so it opens only after the member "
    "has seen it and said yes."
)
CHAT_PROPOSE_KIND = {False: "an open vote", True: "a secret vote"}
CHAT_PROPOSE_NO_DRAFT = "Nothing opened: there is no draft vote yet."
CHAT_PROPOSE_NOT_SEEN = (
    "Nothing opened: the member hasn't seen this draft yet. Show it to them; it can open "
    "once they say yes in their next message."
)
CHAT_PROPOSE_WHICH = (
    "Nothing was opened. You wrote to the member about something else after this draft, so "
    "their yes may be to that. Ask them if they mean opening the vote: \u201c{question}\u201d."
)
CHAT_PROPOSE_DONE = (
    "Opened vote #{id}: \u201c{question}\u201d ({options}). It closes {when}, and everyone "
    "is told about it."
)
VOTE_ROOM_HEAD = "\U0001f5f3\ufe0f New vote #{id}"
VOTE_ROOM_HOW = (
    "Vote in your private chat with me, where I sent you this vote too, or on the Votes "
    "page. Votes aren't taken here. The decision will be posted here when the vote closes."
)
VOTE_CHAT_NONE = "There are no open votes right now."
VOTE_CHAT_NOT_VOTED = "You haven't voted yet."
VOTE_CHAT_YOURS = "Your vote: {choice}"
VOTE_CHAT_DIRECT_ONLY = (
    "To keep your choice secret, I only take votes in a direct chat with me, not in a room "
    "others can read."
)
VOTE_CHAT_NOT_OPEN = "There is no open vote #{id}, so nothing was recorded."
VOTE_CHAT_NO_OPTION = "That isn't one of the options, so I recorded nothing."
VOTE_CHAT_REFUSED = "I couldn't record that: {reason}."
VOTE_CHAT_UNAVAILABLE = "I can't record votes right now. Please vote on the Votes page."
VOTE_CHAT_RECORDED = (
    "Recorded your vote: {choice} on \u201c{question}\u201d. You can change it until {when}."
)
VOTE_CHAT_RECORDED_HIDDEN = (
    "Recorded your vote: {choice} on \u201c{question}\u201d. It is secret and final: it "
    "carries no name, so only you know your choice."
)
VOTE_CHAT_VOTED_HIDDEN = "You have voted. Your choice is secret, so I can't look it up."
VOTE_CHAT_RECORDED_LAST = (
    "Recorded your vote: {choice} on \u201c{question}\u201d. "
    "Everyone has voted, so the vote is now closed."
)
TAP_REMOVED = (
    "Removing a reaction doesn't take your answer back: it still counts. To change it, "
    "tap another one under the same message."
)
TAP_NOT_A_MEMBER = (
    "Only active COMMONS members can answer here, so I didn't record that. "
    "Ask an admin if this is a mistake."
)
TAP_RATE_LIMITED = (
    "That's a lot of taps at once, so I didn't record that one. Please wait a minute."
)
VOTE_CHAT_CANCEL_NO_REASON = "A vote is only cancelled with a reason, so nothing was cancelled."
VOTE_CHAT_CANCEL_NOT_ALLOWED = "Only board members and admins can cancel a vote."
VOTE_CHAT_CANCEL_UNKNOWN = "There is no vote #{id}, so nothing was cancelled."
VOTE_CHAT_CANCEL_DONE = (
    "Cancelled vote #{id}: \u201c{question}\u201d.\nReason: {reason}\n"
    "Your words are kept as written in the decision log. Members will be told, with the "
    "reason in clearer wording where the local model can manage it."
)
VOTE_MSG_OPENED = "\U0001f5f3\ufe0f New vote #{id}"
VOTE_MSG_REMINDER = "\u23f0 Vote #{id} closes today at {time}"
VOTE_MSG_DECIDED = "\u2705 Vote #{id} closed"
VOTE_MSG_UNDECIDED = "\u23f9\ufe0f Vote #{id} closed"
VOTE_MSG_WHAT_FOLLOWS = (
    "They proposed this vote. Ask whether something needs doing now that it is decided. "
    "If so, it can become a task that follows from vote #{id}."
)
VOTE_MSG_CANCELLED = "\U0001f6ab Vote #{id} cancelled"
VOTE_MSG_WHY = "Why: {why}"
VOTE_MSG_NEEDS = "To be decided, an answer {needs}."
VOTE_MSG_BY = "Proposed by {name} \u00b7 {kind}"
VOTE_MSG_OPTIONS = "Options"
VOTE_MSG_REASON = "Reason: {reason}"
VOTE_CHAT_COUNTS = (
    "Abstained: {abstained}. Turnout: {turnout} of {eligible}. Decision log entry #{seq}."
)
VOTE_CHAT_CANCELLED = "Vote #{id} was cancelled: {question}\nReason: {reason}"


# --- Votes tab (app/voting/proposals.py, app/voting/templates/_vote.html) -------------
PROPOSALS_NAV = "Votes"
VOTES_TITLE = "Votes"
VOTES_SUMMARY = "{open} open · {eligible} members can vote"
VOTES_PROPOSE = "+ Propose a vote"
VOTES_HOW = "How voting works"
VOTES_OPEN = "Open votes"
VOTES_OPEN_VOTE = "Open vote"
VOTES_SEE_ALL = "See all votes"
VOTES_NONE_OPEN = "No open votes."
VOTES_PAST = "Past votes"
VOTES_PAST_HINT = "Newest first · each row links to the decision log"
VOTES_NONE_PAST = "No vote has closed yet."
VOTES_NONE_PAST_FILTERED = "No past votes match this filter."
VOTES_ALL_RESULTS = "All results"
VOTES_FILTER = {"decided": "Decided", "undecided": "No decision", "cancelled": "Cancelled"}
VOTES_FILTER_GO = "Filter"
VOTES_FILTER_CLEAR = "Clear filter"
VOTES_COL_CLOSED = "Closed"
VOTES_COL_QUESTION = "Question"
VOTES_COL_RESULT = "Result"
VOTES_COL_TURNOUT = "Turnout"
VOTES_COL_LOG = "Log"
VOTES_COL_BALLOTS = "Kind"
VOTES_BACK = "All votes"
VOTES_NOT_CONFIGURED = "Voting isn't set up yet: an admin has to add the voting rules."

VOTES_CLOSES = "Closes {when}"
VOTES_OPEN_BALLOTS = "Open vote"
VOTES_HIDDEN = "Secret vote"
VOTE_KIND = {False: "open vote", True: "secret vote"}
VOTES_PROPOSED_BY = "Proposed by {name} · {when}"
VOTES_MESSAGE_PROPOSER = "Message {name} in Matrix"
VOTES_YOUR_VOTE = "your vote"
VOTES_ABSTAIN = "Abstain"
VOTES_ABSTAINED = "{n} abstained (not counted) · % of {cast_text}"
VOTES_YOU_ABSTAINED = "you abstained"
VOTES_TURNOUT = "Turnout"
VOTES_OF_VOTED = "of {eligible} voted"
VOTES_TURNOUT_OF = "{turnout} of {eligible}"
VOTES_YOU_CHOSE = "You voted {label}."
VOTES_VOTED_FINAL = "You have voted."
VOTES_HIDDEN_HINT = "Your vote carries no name, so nobody can look up your choice, not even you."
VOTES_NO_BALLOT = "You have no ballot for this vote: who may vote is fixed when a vote opens."
VOTES_WHO_CHOSE = "Who chose what"
VOTES_NOBODY_YET = "Nobody has voted yet."
VOTES_NOT_YET = "You haven't voted yet."
VOTES_GIVE_UP = "If you don't vote by {when}, you give up your vote on this decision."
VOTES_CHANGE_HINT = (
    "One tap votes. Everyone sees your choice, and you can change it until the vote closes."
)
VOTES_HIDDEN_TAP_HINT = "One tap votes. Nobody sees your choice, and it is final."
VOTES_NOTE_NONE = "No votes cast yet."
VOTES_NOTE_AHEAD = (
    "\u201c{label}\u201d is ahead with {ahead}. If it stays there, {label} is decided."
)
VOTES_NOTE_BEHIND = "No answer has {ahead} yet. If it stays that way, there is no decision."
VOTES_CANCELLED = "Cancelled"
VOTES_VOTED = (
    "Your vote on \u201c{question}\u201d is in: {label}. Everyone can see it, and you can "
    "change it until the vote closes."
)
VOTES_VOTED_HIDDEN = (
    "Your vote on \u201c{question}\u201d is in. It is secret and final: nobody can see your choice."
)
VOTES_DEFAULT_OPTIONS = ("Yes", "No")
# Votes close at 23:59 local time, so nobody has to vote at an odd hour.
VOTES_TYPE_RUNS_ONE = "until the end of the next day"
VOTES_TYPE_RUNS_N = "until the end of the day {n} days after it opens"
VOTES_DAYS_UNTIL = "{day} ({n})"
VOTES_DAYS_ONE = "1 day"
VOTES_DAYS_N = "{n} days"
PROPOSAL_DAY_CHANGED = (
    "The day changed since the form opened: voting now runs until the end of {day}. "
    "Publish again if that is right."
)
VOTES_RECORD = "Rules and record"
VOTES_RULE_NO_QUORUM = "An answer {needs}. Abstentions don't count. No quorum."
VOTES_RULE_QUORUM = (
    "An answer {needs}. Abstentions don't count. At least {quorum} of members must vote."
)
VOTES_LOG_OPENED = "Opened: log entry #{seq}"
VOTES_LOG_CLOSED = "Closed with counts: log entry #{seq}"
VOTES_LOG_CANCELLED = "Cancelled: log entry #{seq}"

VOTES_HOW_WINS = "An answer {needs}, unless the proposer chose another rule for that vote."
VOTES_HOW_NO_QUORUM = "No quorum: every vote counts, however many members vote."
VOTES_HOW_QUORUM = "At least {quorum} of members must vote."
VOTES_HOW_ABSTAIN = "Abstain doesn't count as a vote cast."
VOTES_HOW_GIVE_UP = "Not voted when it closes: you gave up your vote on this decision."
VOTES_HOW_UNDECIDED = (
    "No answer over the required share, or a tie: no decision. It can be proposed again right away."
)
VOTES_HOW_ANYONE = (
    "Any member can propose a vote. The board or an admin can cancel one, with a reason "
    "that is logged."
)
VOTES_HOW_OPEN = (
    "Open vote: everyone sees who chose what, and a vote can be changed until it closes."
)
VOTES_HOW_HIDDEN = (
    "Secret vote: only the totals are seen. A vote carries no name, not even in the "
    "database, and is final. The decision log records who voted, never what they chose."
)
VOTES_HOW_LENGTH = "A vote runs {runs}, unless the proposer chooses otherwise."
VOTES_HOW_CONFIG = "Admins set these defaults in the configuration."

PROPOSALS_TZ_NOTE = "Times are {tz} time."
PROPOSAL_OPENED = "Your vote is published. Members can vote now."
PROPOSAL_CANCELLED_DONE = "The vote is cancelled."
PROPOSAL_PICK_ONE = "Please choose one of the options."
PROPOSAL_CANCEL_REASON = "Reason: {reason}"
PROPOSAL_CANCEL = "Cancel this vote"
PROPOSAL_CANCEL_HINT = "Board and admins only. The reason is recorded in the decision log."
PROPOSAL_CANCEL_FIELD = "Why is it cancelled?"

PROPOSAL_FORM_TITLE = "Propose a vote"
PROPOSAL_FORM_INTRO = (
    "Ask one clear question. Once published, the question, the options and the closing "
    "time can't be changed; the board can only cancel it. There is no discussion here."
)
PROPOSAL_DRAFT = "New proposal · draft"
PROPOSAL_NOT_YET_PUBLISHED = "Nothing is published until you click Publish."
PROPOSAL_FIELDS = {
    "question": (
        "Question",
        "Max {n} characters, e.g. \u201cOrder 3 m\u00b3 of firewood this week?\u201d",
    ),
    "why": ("Why", "Optional: a short reason, so members know what they decide."),
    "options": (
        "Options",
        "The first two are needed; up to {n} more, e.g. \u201cWait until Monday\u201d. "
        "Abstain is always offered.",
    ),
    "days": (
        "Voting runs until",
        "The end of that day, 23:59, so nobody has to vote at an odd hour.",
    ),
    "required_share": (
        "Required share",
        "How many of the votes an answer needs. Abstentions don't count. The community's "
        "default is {default}; choose more for big decisions.",
    ),
}
PROPOSAL_OPTION_N = "Option {n}"
PROPOSAL_OPTION_OPTIONAL = "optional alternative"
PROPOSAL_BALLOTS = "Open or secret"
PROPOSAL_OPEN = "Open:"
PROPOSAL_OPEN_TEXT = "everyone sees who chose what, and a vote can be changed until it closes."
PROPOSAL_HIDDEN = "Secret:"
PROPOSAL_HIDDEN_TEXT = (
    "only the totals are seen. A vote carries no name, not even in the database, and is final."
)
PROPOSAL_OPEN_OR_HIDDEN = "Choose an open or a secret vote."
PROPOSAL_DAYS_NUMBER = "Choose the day voting runs until."
PROPOSAL_PUBLISH = "Publish"


# config.changed for a resource or a rentable thing, by what happened to it.
LOG_CONFIG = {
    "resource_categories": {
        "added": "Added the resource {name}",
        "deleted": "Deleted the resource {name}",
        "archived": "Archived the resource {name}",
        "restored": "Restored the resource {name}",
        "changed": "Changed the resource {name}: {fields}",
    },
    "rentable": {
        "added": "Added {name} to the things to rent",
        "deleted": "Deleted {name} from the things to rent",
        "archived": "Archived {name}: it can't be rented any more",
        "restored": "Restored {name}: it can be rented again",
        "changed": "Changed {name}: {fields}",
    },
    "space": {
        "added": "Added the space {name}",
        "deleted": "Deleted the space {name}",
        "archived": "Archived the space {name}",
        "restored": "Restored the space {name}",
        "changed": "Changed the space {name}: {fields}",
    },
    "bed": {
        "added": "Added the bed {name}",
        "deleted": "Deleted the bed {name}",
        "archived": "Archived the bed {name}",
        "restored": "Restored the bed {name}",
        "changed": "Changed the bed {name}: {fields}",
    },
    "tent": {
        "added": "Added the tent {name}",
        "deleted": "Deleted the tent {name}",
        "archived": "Archived the tent {name}",
        "restored": "Restored the tent {name}",
        "changed": "Changed the tent {name}: {fields}",
    },
}
# Lines signed before rentals had their name say "bookable.<slug>".
LOG_CONFIG["bookable"] = LOG_CONFIG["rentable"]
# The form labels the changed fields are named by, for each kind of setting.
LOG_CONFIG_FIELDS = {
    "resource_categories": RESOURCES_FIELDS,
    "rentable": RENTABLE_FIELDS,
    "bookable": RENTABLE_FIELDS,
    "space": PLACES_FIELDS,
    "bed": PLACES_FIELDS,
    "tent": PLACES_FIELDS,
}
LOG_FIELD_NAMES = {"position": "order", "shortage_threshold": "warning level"}


# --- Contribution page and badges (app/badges/impact.py, app/badges/impact_page.py) ---------
ME_NAV = "My contributions"
ME_TITLE = "My contributions"
ME_INTRO = (
    "What you gave to the community, and the badges you earned for taking part. "
    "Only you see this page."
)
ME_BADGES = "Badges"
ME_BADGES_HINT = "Badges count taking part (logging, keeping rentals), never how much anyone uses."
ME_BADGE_EARNED = "Earned {when}"
ME_BADGE_PROGRESS = "{value} of {target}"
ME_BADGE_NOT_COUNTED = "Not counted yet: comes with voting in COMMONS."
ME_NO_BADGES = "The community hasn't set up any badges yet."
ME_ENTRIES = "Logged by you"
ME_ENTRIES_TOTAL = "{count} entries"
ME_SHARE = "{mine} of the {all} {name} entries in the last 30 days were yours."
ME_SHARE_NONE = "None of the {name} entries in the last 30 days."
ME_RECENT = "Your latest entries"
ME_UNDONE = "undone"
ME_NO_ENTRIES = (
    'Nothing logged yet. Tell the COMMONS bot something like "water tank reading 800 l".'
)
ME_RENTALS = "Your rentals"
ME_RENTALS_TOTAL = "{count} rentals so far"
ME_NO_RENTALS = "No rentals yet."
ME_RENTAL_CANCELLED = "cancelled"
ME_RENTAL_RETURNED = "given back {when}"
ME_EXPORT = "Download my data"
ME_EXPORT_HINT = "Everything COMMONS holds about you, as a JSON file: entries, rentals, badges."
ME_COL_WHEN = "When"
ME_COL_WHAT = "What"
ME_COL_THING = "Thing"
ME_ENTRY_TYPES = {"reading": "reading", "use": "used", "add": "added"}

# The chat answer to "what have I contributed?" / "my badges".
CHAT_ME = "{contributions}Badges: {badges}.\nEverything, and your data to download: {url}"
CHAT_ME_ENTRIES = "You logged {count} entries ({parts})"
CHAT_ME_ENTRIES_NONE = "You haven't logged anything yet"
CHAT_ME_RENTALS = "{count} rentals so far"
CHAT_ME_RENTALS_NONE = "no rentals yet"
CHAT_ME_BADGE_EARNED = "{name} ✓"
CHAT_ME_BADGE_PROGRESS = "{name} {value}/{target}"
CHAT_ME_BADGE_NOT_COUNTED = "{name} (not counted yet)"
CHAT_ME_NO_BADGES = "none set up yet"

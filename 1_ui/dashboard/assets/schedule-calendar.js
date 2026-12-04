// Calendar of the schedule modal (components/schedule_panel.py). DatePicker calls this for
// every day it draws; `options` comes from the server (mark_calendar in gui_callbacks.py):
// `marks` = {"YYYY-MM-DD": ["suspend", "irrigate"]}, computed for `month` = "YYYY-MM".
//
// A day with windows gets a short bar under its number, one colour per mode, drawn as a
// background image so the selected-day background still shows.
//
// Dash cannot read which month DatePicker shows, and the arrows do not change its value.
// So when the 15th is drawn (always in the month shown) and the marks are for another month,
// that month goes to the schedule-month store, and the server answers with its marks.
window.dashMantineFunctions = window.dashMantineFunctions || {};

let scheduleAsked = null;   // last request: "<month shown>/<month of the marks>", once per pair

window.dashMantineFunctions.scheduleDayProps = function (date, options) {
    const pad = (n) => String(n).padStart(2, "0");
    const key = typeof date === "string"
        ? date.slice(0, 10)
        : `${date.getFullYear()}-${pad(date.getMonth() + 1)}-${pad(date.getDate())}`;
    const month = key.slice(0, 7);
    if (key.endsWith("-15") && month !== options.month && scheduleAsked !== `${month}/${options.month}`) {
        scheduleAsked = `${month}/${options.month}`;
        // later: this runs while the calendar renders, when Dash must not be updated
        setTimeout(() => window.dash_clientside.set_props("schedule-month", { data: month }));
    }
    const modes = options.marks[key];
    if (!modes || !modes.length) {
        return {};
    }
    const color = { suspend: "var(--mantine-color-red-5)", irrigate: "var(--mantine-color-blue-5)" };
    const stops = modes.map((mode, i) => {
        const from = (100 * i) / modes.length, to = (100 * (i + 1)) / modes.length;
        return `${color[mode]} ${from}% ${to}%`;
    });
    return {
        style: {
            backgroundImage: `linear-gradient(to right, ${stops.join(", ")})`,
            backgroundSize: "60% 3px",
            backgroundPosition: "center bottom 4px",
            backgroundRepeat: "no-repeat",
        },
    };
};

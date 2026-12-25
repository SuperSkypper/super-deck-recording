const manifest = {"name":"Super Deck Recording"};
const API_VERSION = 2;
const internalAPIConnection = window.__DECKY_SECRET_INTERNALS_DO_NOT_USE_OR_YOU_WILL_BE_FIRED_deckyLoaderAPIInit;
if (!internalAPIConnection) {
    throw new Error('[@decky/api]: Failed to connect to the loader as as the loader API was not initialized. This is likely a bug in Decky Loader.');
}
let api;
try {
    api = internalAPIConnection.connect(API_VERSION, manifest.name);
}
catch {
    api = internalAPIConnection.connect(1, manifest.name);
    console.warn(`[@decky/api] Requested API version ${API_VERSION} but the running loader only supports version 1. Some features may not work.`);
}
if (api._version != API_VERSION) {
    console.warn(`[@decky/api] Requested API version ${API_VERSION} but the running loader only supports version ${api._version}. Some features may not work.`);
}
const callable = api.callable;
const h = SP_REACT.createElement;
const { ButtonItem, DropdownItem, PanelSection, PanelSectionRow, ToggleField } = DFL;
const getStatus = callable("get_status");
const getGames = callable("get_games");
const setEnabled = callable("set_enabled");
const setExcluded = callable("set_excluded");

function Content() {
    const [status, showStatus] = SP_REACT.useState(null);
    const [games, showGames] = SP_REACT.useState({});
    const [selected, select] = SP_REACT.useState(undefined);
    const [busy, setBusy] = SP_REACT.useState(false);
    const [error, showError] = SP_REACT.useState("");
    const revision = SP_REACT.useRef(0);

    SP_REACT.useEffect(() => {
        let active = true;
        async function refresh() {
            const requestRevision = revision.current;
            try {
                const next = await getStatus();
                if (active && requestRevision === revision.current) showStatus(next);
            } catch {
                if (active) showError("Could not load recording status.");
            }
        }
        refresh();
        getGames().then(next => {
            if (active) showGames(next);
        }).catch(() => {
            if (active) showError("Could not load installed games.");
        });
        const timer = setInterval(refresh, 1500);
        return () => {
            active = false;
            clearInterval(timer);
        };
    }, []);

    async function update(action) {
        revision.current++;
        setBusy(true);
        showError("");
        try {
            showStatus(await action());
        } catch {
            showError("Could not save the recording setting.");
        } finally {
            revision.current++;
            setBusy(false);
        }
    }

    const excluded = status?.excluded ?? {};
    const options = Object.entries(games)
        .filter(([id]) => !(id in excluded))
        .sort(([, left], [, right]) => left.localeCompare(right))
        .map(([id, label]) => ({ data: id, label }));
    const current = status?.current;
    const addCurrent = current && !(current in excluded);
    const row = (element, key) => h(PanelSectionRow, { key }, element);
    const detail = (message, key) => row(h("div", { style: { overflowWrap: "anywhere" } }, message), key);

    return h(SP_REACT.Fragment, null,
        h(PanelSection, { title: "Recording" },
            row(h(ToggleField, {
                label: "Record games automatically",
                checked: status?.enabled ?? false,
                disabled: busy || !status,
                onChange: enabled => update(() => setEnabled(enabled)),
            }), "toggle"),
            detail(status?.message ?? "Loading…", "status"),
            status?.folder && detail(status.folder, "folder"),
            status?.lastFile && detail("Last saved · " + status.lastFile, "last"),
            error && detail(error, "error")
        ),
        h(PanelSection, { title: "Excluded games" },
            options.length > 0 && row(h(DropdownItem, {
                label: "Installed games",
                rgOptions: options,
                selectedOption: selected,
                strDefaultLabel: "Select a game",
                onChange: option => select(option.data),
            }), "picker"),
            selected && !(selected in excluded) && row(h(ButtonItem, {
                disabled: busy,
                onClick: () => update(() => setExcluded(selected, true)),
            }, "Exclude selected game"), "add"),
            addCurrent && row(h(ButtonItem, {
                disabled: busy,
                onClick: () => update(() => setExcluded(current, true)),
            }, "Exclude running game"), "current"),
            ...Object.entries(excluded).map(([id, name]) => row(h(ButtonItem, {
                label: name,
                disabled: busy,
                onClick: () => update(() => setExcluded(id, false)),
            }, "Remove from exclusions"), id))
        )
    );
}

export default function plugin() {
    return {
        name: "Super Deck Recording",
        title: h("div", null, "Super Deck Recording"),
        icon: h("span", { "aria-hidden": true }, "⏺"),
        content: h(Content),
    };
}

import "./userCache";
import { createApp, h } from "vue";
import {
  Badge,
  Button,
  Dialog,
  ErrorMessage,
  FeatherIcon,
  FormControl,
  frappeRequest,
  FrappeUI,
  setConfig,
  TextInput,
  toast,
  Tooltip,
} from "frappe-ui";
import { createPinia } from "pinia";
import App from "./App.vue";
import { spritePlugin } from "frappe-ui/icons";
import { createDialog } from "./components/dialogs";
import "./index.css";
import { router } from "./router";
import { telemetryPlugin } from "frappe-ui/frappe";
import { isCustomerPortal } from "@/utils";
import { translationPlugin } from "./translation";
import CircleAlert from "~icons/lucide/circle-alert";
import { initSocket } from "./socket";
import { isChunkLoadError, reloadOnce } from "./chunkReload";

const globalComponents = {
  Badge,
  Button,
  Dialog,
  ErrorMessage,
  FeatherIcon,
  FormControl,
  Tooltip,
  TextInput,
};

setConfig("resourceFetcher", frappeRequest);
setConfig("serverMessagesHandler", (msgs) => {
  if (isCustomerPortal.value) {
    return;
  }
  msgs.forEach((msg) => {
    msg = JSON.parse(msg);
    if (msg && msg.message == "Feedback email has been sent to the customer.") {
      toast.success(msg.message);
      return;
    }
    toast.create({
      message: msg.message,
      icon: h(CircleAlert, { class: "text-ink-blue-5" }),
    });
  });
});
setConfig("fallbackErrorHandler", (error) => {
  const msg = error.exc_type
    ? (error.messages || error.message || []).join(", ")
    : error.message;
  toast.error(msg);
});

const pinia = createPinia();
const app = createApp(App);

// The app opens its own socket below; the plugin default would open a second, unused one.
app.use(FrappeUI, { socketio: false });
app.use(spritePlugin);
app.use(pinia);
app.use(router);
app.use(translationPlugin);
// The plugin downloads the telemetry client from a third-party origin before it
// checks whether telemetry is enabled, so only install it when the boot says so.
if (window.telemetry?.enabled) {
  app.use(telemetryPlugin, { app_name: "helpdesk" });
}

for (const c in globalComponents) {
  app.component(c, globalComponents[c]);
}

app.config.globalProperties.$dialog = createDialog;

function reloadForStaleChunk() {
  // Offline, the reload would only reach the browser's error page.
  if (navigator.onLine === false) return false;
  let storage = null;
  try {
    storage = window.sessionStorage;
  } catch {
    // Storage blocked: reloadOnce then refuses to reload.
  }
  return reloadOnce(storage, Date.now(), () => window.location.reload());
}

window.addEventListener("vite:preloadError", (event) => {
  if (reloadForStaleChunk()) event.preventDefault();
});
router.onError((err) => {
  if (isChunkLoadError(err) && reloadForStaleChunk()) return;
  console.error(err);
});
app.config.errorHandler = (err) => {
  if (isChunkLoadError(err) && reloadForStaleChunk()) return;
  console.error(err);
};

let socket;
if (import.meta.env.DEV) {
  frappeRequest({
    url: "/api/method/helpdesk.www.helpdesk.index.get_context_for_dev",
  }).then((values) => {
    for (let key in values) {
      window[key] = values[key];
    }
    if (window.dir) document.documentElement.dir = window.dir;
    if (window.lang) document.documentElement.lang = window.lang;
    socket = initSocket();
    app.config.globalProperties.$socket = socket;
    app.mount("#app");
  });
} else {
  socket = initSocket();
  app.config.globalProperties.$socket = socket;
  app.mount("#app");
}

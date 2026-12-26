import { defineStore } from "pinia";
import { call } from "frappe-ui";

interface MakeCallParams {
  number?: string;
  doctype?: string;
  docname?: string;
}

interface SetLinkDocParams {
  docname: string;
  doctype: string;
}

export const useTelephonyStore = defineStore("telephony", {
  state: () => ({
    isLoading: false,
    isCallingEnabled: false,
    // Latches on the first time calling is enabled and never resets, so the
    // call UI stays mounted (and a call in progress survives) if a refetch
    // turns calling off.
    callingWasEnabled: false,
    isTwilioEnabled: false,
    isExotelEnabled: false,
    defaultCallingMedium: "",
    callMethod: (params: MakeCallParams) => {},
    linkDoc: {
      doctype: "",
      docname: "",
    },
  }),
  actions: {
    setMakeCall(value: (params: MakeCallParams) => void) {
      this.callMethod = value;
    },
    setDefaultCallingMedium(value: string) {
      this.defaultCallingMedium = value;
    },
    makeCall(params: MakeCallParams) {
      this.callMethod(params);
    },
    setIsCallingEnabled(value: boolean) {
      this.isCallingEnabled = value;
      if (value) this.callingWasEnabled = true;
    },
    async fetchCallIntegrationStatus() {
      try {
        this.isLoading = true;
        const data = await call("telephony.api.is_call_integration_enabled");
        this.isTwilioEnabled = Boolean(data.twilio_enabled);
        this.isExotelEnabled = Boolean(data.exotel_enabled);
        this.defaultCallingMedium = data.default_calling_medium;
        this.isCallingEnabled = this.isTwilioEnabled || this.isExotelEnabled;
        if (this.isCallingEnabled) this.callingWasEnabled = true;
      } catch (error) {
        console.error("Failed to fetch call integration status:", error);
      } finally {
        this.isLoading = false;
      }
    },
    setLinkDoc(params: SetLinkDocParams) {
      this.linkDoc.docname = params.docname;
      this.linkDoc.doctype = params.doctype;
    },
  },
});

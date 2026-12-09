import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import { describe, expect, it, vi } from "vitest";
import type { Api } from "../api/client";
import { ApiError } from "../api/client";
import { ApiProvider } from "../api/ApiContext";
import type { SowDraft } from "../api/types";
import { SowImportPage } from "./SowImportPage";

const draft: SowDraft = {
  filename: "sow.pdf", method: "ocr", pages: 2, warning: null,
  fields: {
    title: { value: "Northwind Route Optimisation", evidence: "SOW Title: Northwind Route Optimisation" },
    counterparty_name: { value: "Northwind Freight plc", evidence: "Supplier: Northwind Freight plc" },
    client_name: { value: "Contoso Retail Ltd", evidence: "Client: Contoso Retail Ltd" },
    start_date: { value: "2027-01-01", evidence: "Effective Date: 1 January 2027" },
    end_date: { value: "2027-12-31", evidence: "End Date: 31 December 2027" },
    value: { value: "75000.00", evidence: "Total Fees: GBP 75,000" },
    currency: { value: "GBP", evidence: "Total Fees: GBP 75,000" },
    payment_terms: { value: null, evidence: null },
    notice_period_days: { value: 60, evidence: "60 days' written notice" },
  },
  deliverables: ["Route model", "Weekly dashboard"],
  missing: ["payment_terms"],
  text_preview: "STATEMENT OF WORK ...",
};

function setup(api: Partial<Api>) {
  render(
    <ApiProvider api={api as Api}>
      <MemoryRouter initialEntries={["/contracts/import-sow"]}>
        <Routes>
          <Route path="/contracts/import-sow" element={<SowImportPage />} />
          <Route path="/contracts/:id" element={<h1>Contract page</h1>} />
        </Routes>
      </MemoryRouter>
    </ApiProvider>,
  );
}

const file = new File(["%PDF"], "sow.pdf", { type: "application/pdf" });

async function extract(api: Partial<Api>) {
  setup(api);
  await userEvent.upload(screen.getByLabelText("SOW document"), file);
  await userEvent.click(screen.getByRole("button", { name: "Extract details" }));
  await screen.findByRole("heading", { name: "Review extracted details" });
}

describe("SowImportPage", () => {
  it("shows the extracted draft for review, with evidence and missing fields flagged", async () => {
    const extractSow = vi.fn().mockResolvedValue(draft);
    await extract({ extractSow });
    expect(extractSow).toHaveBeenCalledWith(file);
    expect(screen.getByLabelText("Title")).toHaveValue("Northwind Route Optimisation");
    expect(screen.getByLabelText("Value")).toHaveValue("75000.00");
    expect(screen.getByText("Read with OCR (2 pages)")).toBeInTheDocument();
    expect(screen.getAllByText("Total Fees: GBP 75,000", { selector: ".evidence" })).toHaveLength(2); // value + currency
    expect(screen.getByText(/Not found in the document/)).toBeInTheDocument();
    expect(screen.getByLabelText("Deliverables (one per line)")).toHaveValue("Route model\nWeekly dashboard");
  });

  it("only saves after a person confirms the review, and records edited fields", async () => {
    const confirmSow = vi.fn().mockResolvedValue({ id: 42 });
    await extract({ extractSow: vi.fn().mockResolvedValue(draft), confirmSow });

    const save = screen.getByRole("button", { name: "Validate and save" });
    expect(save).toBeDisabled();

    const title = screen.getByLabelText("Title");
    await userEvent.clear(title);
    await userEvent.type(title, "Route Optimisation 2027");
    await userEvent.type(screen.getByLabelText("Payment terms"), "Net 30");
    await userEvent.click(screen.getByLabelText(/I have checked these details against the document/));
    expect(save).toBeEnabled();
    await userEvent.click(save);

    expect(confirmSow).toHaveBeenCalledWith(file, expect.objectContaining({
      title: "Route Optimisation 2027", counterparty_name: "Northwind Freight plc", value: "75000.00",
      currency: "GBP", start_date: "2027-01-01", end_date: "2027-12-31", notice_period_days: 60,
      payment_terms: "Net 30", deliverables: ["Route model", "Weekly dashboard"],
      edited_fields: ["payment_terms", "title"], reviewed: true,
    }));
    expect(await screen.findByRole("heading", { name: "Contract page" })).toBeInTheDocument();
  });

  it("shows server errors on save and keeps the draft", async () => {
    await extract({ extractSow: vi.fn().mockResolvedValue(draft),
                    confirmSow: vi.fn().mockRejectedValue(new ApiError(422, "end_date must be on or after start_date")) });
    await userEvent.click(screen.getByLabelText(/I have checked/));
    await userEvent.click(screen.getByRole("button", { name: "Validate and save" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("end_date must be on or after start_date");
    expect(screen.getByLabelText("Title")).toHaveValue("Northwind Route Optimisation");
  });

  it("can discard the draft", async () => {
    await extract({ extractSow: vi.fn().mockResolvedValue(draft) });
    await userEvent.click(screen.getByRole("button", { name: "Discard" }));
    expect(screen.queryByRole("heading", { name: "Review extracted details" })).not.toBeInTheDocument();
  });
});

import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router-dom";
import { describe, expect, it, vi } from "vitest";
import type { Api } from "../api/client";
import { ApiError } from "../api/client";
import { ApiProvider } from "../api/ApiContext";
import type { User } from "../api/types";
import { ChatAssistant } from "./ChatAssistant";

const user: User = { id: 1, email: "r@x.com", full_name: "Rita Requester", role: "requester" };

function setup(api: Partial<Api>) {
  const full = { assistantStatus: vi.fn().mockResolvedValue({ mode: "generative", provider: "gemini" }), ...api };
  render(
    <ApiProvider api={full as Api}>
      <MemoryRouter><ChatAssistant user={user} /></MemoryRouter>
    </ApiProvider>,
  );
  return full;
}

async function open() {
  await userEvent.click(screen.getByRole("button", { name: /ask clm assistant/i }));
}

describe("ChatAssistant", () => {
  it("opens a panel that shows the user's role and the AI mode", async () => {
    setup({});
    await open();
    expect(screen.getByRole("dialog", { name: "CLM Assistant" })).toBeInTheDocument();
    expect(screen.getByText(/Answers are limited to what the Requester role can see/)).toBeInTheDocument();
    expect(await screen.findByText("Generative AI (gemini)")).toBeInTheDocument();
  });

  it("sends the question with earlier turns and shows the answer with source links", async () => {
    const chat = vi.fn()
      .mockResolvedValueOnce({ answer: "You have 2 contracts.", refused: false, mode: "generative", sources: [] })
      .mockResolvedValueOnce({ answer: "It ends on 31 Dec 2027.", refused: false, mode: "generative",
                               sources: [{ contract_id: 7, title: "Northwind MSA" }] });
    setup({ chat });
    await open();
    const input = screen.getByLabelText("Ask a question");
    await userEvent.type(input, "How many contracts do I have?{Enter}");
    expect(await screen.findByText("You have 2 contracts.")).toBeInTheDocument();

    await userEvent.type(input, "When does the MSA end?");
    await userEvent.click(screen.getByRole("button", { name: "Send" }));
    expect(await screen.findByText("It ends on 31 Dec 2027.")).toBeInTheDocument();
    expect(chat).toHaveBeenLastCalledWith("When does the MSA end?", [
      { role: "user", content: "How many contracts do I have?" },
      { role: "assistant", content: "You have 2 contracts." },
    ]);
    expect(screen.getByRole("link", { name: "Northwind MSA" })).toHaveAttribute("href", "/contracts/7");
  });

  it("styles refusals distinctly", async () => {
    setup({ chat: vi.fn().mockResolvedValue({ answer: "Information not available for the role.", refused: true,
                                               mode: "refused", sources: [] }) });
    await open();
    await userEvent.type(screen.getByLabelText("Ask a question"), "Globex penalty?{Enter}");
    const msg = await screen.findByText("Information not available for the role.");
    expect(msg.closest(".chat-msg")).toHaveClass("refused");
  });

  it("shows errors and disables Send for an empty question", async () => {
    setup({ chat: vi.fn().mockRejectedValue(new ApiError(500, "Server error")) });
    await open();
    expect(screen.getByRole("button", { name: "Send" })).toBeDisabled();
    await userEvent.type(screen.getByLabelText("Ask a question"), "hi{Enter}");
    expect(await screen.findByRole("alert")).toHaveTextContent("Server error");
  });

  it("labels search-only mode when no AI model is configured", async () => {
    setup({ assistantStatus: vi.fn().mockResolvedValue({ mode: "search", provider: null }) });
    await open();
    await waitFor(() => expect(screen.getByText(/Search only/)).toBeInTheDocument());
  });
});

"""What a human operator needs: see the queue, take a ticket, answer, and give it back."""

from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, Request

from app.api.auth import Identity, operator
from app.api.schemas import CloseIn, MessageOut, OperatorReplyIn, TicketDetailOut, TicketOut
from app.errors import TicketConflict, TicketNotFound
from app.guardrails import pii
from app.tools.handoff import Ticket

router = APIRouter(prefix="/operator/tickets", tags=["operator"])
Operator = Annotated[Identity, Depends(operator)]


async def _take(request: Request, protocol: str, name: str) -> Ticket:
    try:
        return await request.app.state.queue.claim(protocol, name)
    except TicketNotFound as error:
        raise HTTPException(404, "no such ticket") from error
    except TicketConflict as error:
        raise HTTPException(409, str(error)) from error


@router.get("", summary="The queue: most urgent first, then oldest")
async def list_tickets(
    request: Request, caller: Operator, status: Literal["open", "in_progress", "closed"] = "open"
) -> list[TicketOut]:
    return [TicketOut(**t.model_dump()) for t in await request.app.state.queue.list(status)]


@router.get("/{protocol}", summary="A ticket and its whole conversation")
async def read_ticket(protocol: str, request: Request, caller: Operator) -> TicketDetailOut:
    if not (ticket := await request.app.state.queue.get(protocol)):
        raise HTTPException(404, "no such ticket")
    messages = (
        await request.app.state.conversations.messages(ticket.conversation_id)
        if ticket.conversation_id
        else []
    )
    return TicketDetailOut(**ticket.model_dump(), messages=[MessageOut.of(m) for m in messages])


@router.post("/{protocol}/claim", summary="Take the conversation: the assistant stops answering")
async def claim(protocol: str, request: Request, caller: Operator) -> TicketOut:
    return TicketOut(**(await _take(request, protocol, caller.sub)).model_dump())


@router.post("/{protocol}/reply", status_code=201, summary="Answer the customer, taking the ticket")
async def reply(
    protocol: str, body: OperatorReplyIn, request: Request, caller: Operator
) -> MessageOut:
    ticket = await _take(request, protocol, caller.sub)
    if not ticket.conversation_id:
        raise HTTPException(409, "the conversation of this ticket no longer exists")
    text = pii.mask(body.message).text
    message = await request.app.state.conversations.add(
        ticket.conversation_id, "operator", text, caller.sub, protocol
    )
    return MessageOut.of(message)


@router.post("/{protocol}/close", summary="Give the conversation back to the assistant")
async def close(protocol: str, body: CloseIn, request: Request, caller: Operator) -> TicketOut:
    await _take(request, protocol, caller.sub)
    resolution = pii.mask(body.resolution).text
    ticket = await request.app.state.queue.close(protocol, caller.sub, resolution)
    return TicketOut(**ticket.model_dump())

from pydantic import BaseModel


class ChangePasswordIn(BaseModel):
    current_password: str
    new_password: str

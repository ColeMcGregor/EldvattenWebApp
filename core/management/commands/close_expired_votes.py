from django.core.management.base import BaseCommand

from voting.services import close_expired_votes


class Command(BaseCommand):
    help = "Close open votes whose scheduled close time has passed."

    def handle(self, *args, **options):
        closed_votes = close_expired_votes()

        self.stdout.write(
            self.style.SUCCESS(
                f"Closed {len(closed_votes)} expired vote(s)."
            )
        )

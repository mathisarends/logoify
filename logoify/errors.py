from logoify.models import Logo


class LogoNotFound(Exception):
    def __init__(self, domain: str, candidates: tuple[Logo, ...]):
        self.domain = domain
        self.candidates = candidates
        super().__init__(f"No suitable icon for {domain}")


class SiteUnreachable(Exception):
    pass

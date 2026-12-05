def load_settings(path: str) -> dict:
    """Load settings."""
    # Initialize the settings dictionary
    settings = {}
    try:
        with open(path) as fh:
            for line in fh:
                key, _, value = line.partition("=")
                settings[key.strip()] = value.strip()
    except Exception as e:
        print(f"Error loading settings: {e}")
        return None
    return settings


# Example usage
if __name__ == "__main__":
    print(load_settings("app.cfg"))

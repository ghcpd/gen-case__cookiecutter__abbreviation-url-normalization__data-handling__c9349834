"""Global configuration handling."""

from __future__ import annotations

import collections
import copy
import logging
import os
import warnings
from typing import TYPE_CHECKING, Any

import yaml

from cookiecutter.exceptions import ConfigDoesNotExistException, InvalidConfiguration

if TYPE_CHECKING:
    from pathlib import Path

logger = logging.getLogger(__name__)

USER_CONFIG_PATH = os.path.expanduser('~/.cookiecutterrc')

BUILTIN_ABBREVIATIONS = {
    'gh': 'https://github.com/{0}.git',
    'gl': 'https://gitlab.com/{0}.git',
    'bb': 'https://bitbucket.org/{0}',
}

# Config keys whose values represent filesystem directory paths
# and should be expanded and normalized.
_PATH_CONFIG_KEYS = frozenset({'cookiecutters_dir', 'replay_dir'})

# All recognized top-level config keys for validation purposes
_RECOGNIZED_CONFIG_KEYS = frozenset({
    'cookiecutters_dir',
    'replay_dir',
    'default_context',
    'abbreviations',
})

DEFAULT_CONFIG = {
    'cookiecutters_dir': os.path.expanduser('~/.cookiecutters/'),
    'replay_dir': os.path.expanduser('~/.cookiecutter_replay/'),
    'default_context': collections.OrderedDict([]),
    'abbreviations': BUILTIN_ABBREVIATIONS,
}


def _expand_path(path: str) -> str:
    """Expand both environment variables and user home in the given path.

    Also normalizes the resulting path to resolve redundant separators,
    up-level references, and ensure consistent formatting.
    """
    path = os.path.expandvars(path)
    path = os.path.expanduser(path)
    return os.path.normpath(path)


def _normalize_config_paths(config_dict: dict[str, Any]) -> dict[str, Any]:
    """Normalize all directory path values in a config dict.

    Expands environment variables and user home directory references,
    then normalizes the path for consistency.

    :param config_dict: The configuration dictionary to normalize.
    :return: The config dict with normalized path values.
    """
    for key in _PATH_CONFIG_KEYS:
        if key in config_dict:
            raw_path = config_dict[key]
            if isinstance(raw_path, str):
                config_dict[key] = _expand_path(raw_path)
    return config_dict


def _normalize_git_url(url: str) -> str:
    """Ensure a Git repository URL ends with .git for consistency.

    Many Git hosting services accept URLs both with and without the .git
    suffix. Normalizing to always include .git ensures consistent behavior
    across cloning operations.

    :param url: The repository URL template to normalize.
    :return: The normalized URL template.
    """
    git_schemes = ('https://', 'http://', 'git://', 'ssh://')
    if isinstance(url, str) and url.startswith(git_schemes) and not url.endswith('.git'):
        return url + '.git'
    return url


def _normalize_abbreviations(abbreviations: dict[str, str]) -> dict[str, str]:
    """Normalize all abbreviation URL templates for consistency.

    Ensures that all Git hosting abbreviation URLs have a .git suffix,
    following the convention used by GitHub and GitLab abbreviations.

    :param abbreviations: A dict mapping abbreviation prefixes to URL templates.
    :return: The normalized abbreviation dict.
    """
    return {key: _normalize_git_url(url) for key, url in abbreviations.items()}


def _validate_config_keys(config_dict: dict[str, Any], config_path: str = '') -> None:
    """Warn about unrecognized top-level configuration keys.

    :param config_dict: The raw config dictionary loaded from YAML.
    :param config_path: Path to the config file (for warning context).
    """
    unrecognized = set(config_dict.keys()) - _RECOGNIZED_CONFIG_KEYS
    for key in sorted(unrecognized):
        source = f" in {config_path}" if config_path else ""
        warnings.warn(
            f"Unrecognized config key '{key}'{source}. "
            f"Valid keys are: {', '.join(sorted(_RECOGNIZED_CONFIG_KEYS))}",
            UserWarning,
            stacklevel=3,
        )


def merge_configs(default: dict[str, Any], overwrite: dict[str, Any]) -> dict[str, Any]:
    """Recursively update a dict with the key/value pair of another.

    Dict values that are dictionaries themselves will be updated, whilst
    preserving existing keys.
    """
    new_config = copy.deepcopy(default)

    for k, v in overwrite.items():
        # Make sure to preserve existing items in
        # nested dicts, for example `abbreviations`
        if isinstance(v, dict):
            new_config[k] = merge_configs(default.get(k, {}), v)
        else:
            new_config[k] = v

    return new_config


def get_config(config_path: Path | str) -> dict[str, Any]:
    """Retrieve the config from the specified path, returning a config dict."""
    if not os.path.exists(config_path):
        msg = f'Config file {config_path} does not exist.'
        raise ConfigDoesNotExistException(msg)

    logger.debug('config_path is %s', config_path)
    with open(config_path, encoding='utf-8') as file_handle:
        try:
            yaml_dict = yaml.safe_load(file_handle) or {}
        except yaml.YAMLError as e:
            msg = f'Unable to parse YAML file {config_path}.'
            raise InvalidConfiguration(msg) from e
        if not isinstance(yaml_dict, dict):
            msg = f'Top-level element of YAML file {config_path} should be an object.'
            raise InvalidConfiguration(msg)

    _validate_config_keys(yaml_dict, str(config_path))

    config_dict = merge_configs(DEFAULT_CONFIG, yaml_dict)

    _normalize_config_paths(config_dict)

    if 'abbreviations' in config_dict:
        config_dict['abbreviations'] = _normalize_abbreviations(
            config_dict['abbreviations']
        )

    return config_dict


def get_user_config(
    config_file: str | None = None,
    default_config: bool | dict[str, Any] = False,
) -> dict[str, Any]:
    """Return the user config as a dict.

    If ``default_config`` is True, ignore ``config_file`` and return default
    values for the config parameters.

    If ``default_config`` is a dict, merge values with default values and return them
    for the config parameters.

    If a path to a ``config_file`` is given, that is different from the default
    location, load the user config from that.

    Otherwise look up the config file path in the ``COOKIECUTTER_CONFIG``
    environment variable. If set, load the config from this path. This will
    raise an error if the specified path is not valid.

    If the environment variable is not set, try the default config file path
    before falling back to the default config values.
    """
    # Do NOT load a config. Merge provided values with defaults and return them instead
    if default_config and isinstance(default_config, dict):
        result = _normalize_config_paths(merge_configs(DEFAULT_CONFIG, default_config))
        result['abbreviations'] = _normalize_abbreviations(result['abbreviations'])
        return result

    # Do NOT load a config. Return defaults instead.
    if default_config:
        logger.debug("Force ignoring user config with default_config switch.")
        result = _normalize_config_paths(copy.copy(DEFAULT_CONFIG))
        result['abbreviations'] = _normalize_abbreviations(result['abbreviations'])
        return result

    # Load the given config file
    if config_file and config_file is not USER_CONFIG_PATH:
        logger.debug("Loading custom config from %s.", config_file)
        return get_config(config_file)

    try:
        # Does the user set up a config environment variable?
        env_config_file = os.environ['COOKIECUTTER_CONFIG']
    except KeyError:
        # Load an optional user config if it exists
        # otherwise return the defaults
        if os.path.exists(USER_CONFIG_PATH):
            logger.debug("Loading config from %s.", USER_CONFIG_PATH)
            return get_config(USER_CONFIG_PATH)
        logger.debug("User config not found. Loading default config.")
        result = _normalize_config_paths(copy.copy(DEFAULT_CONFIG))
        result['abbreviations'] = _normalize_abbreviations(result['abbreviations'])
        return result
    else:
        # There is a config environment variable. Try to load it.
        # Do not check for existence, so invalid file paths raise an error.
        logger.debug("User config not found or not specified. Loading default config.")
        return get_config(env_config_file)

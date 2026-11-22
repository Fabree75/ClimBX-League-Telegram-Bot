- Implement streak system to encourage participation from students of all levels:
    - Multiplier of points based on streak
    - Show streak in profile
    - Leaderboard of streaks?

- Change registration / profile system:
    - Add level information of each climber
    - Add arkose app profile link
    - Being able to check other people's profiles??
    - If all the above, add menu / options to edit what information is public
    - Add a way for users to visit other climber's profiles (normal students and routesetters only see public info, admins see all info)

- Test route submission with someone else (submission summary appearing in admins' chats automatically, among others)

- Add message "disappearance" flow, so that when in a succession of actions, when clicking open menu buttons, etc, the previous message gets substituted by the new one instead of sending a new message every time. However, slash commands generate a new message (needed since otherwise last message would be the user's). For menus, make it as pages so each page is one of the menus that the user is allowed to see.

- For certain moments where the user can cancel an action, add the option to go back to the previous message state instead of cancelling (which resets all the progress within that commands chain. An example of this would be when creating a route, since if you do a mistake you can't in the name for instance you can't go back to change it without having to create it from the beginning again). In any case, whenever a user can type /cancel to cancel an action, add the corresponding "cancel" gui button to the message (in some of them the button is still not there)